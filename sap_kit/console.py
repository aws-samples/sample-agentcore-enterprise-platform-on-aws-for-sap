# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A use case's web console: a single-page app (SPA) on private S3 behind CloudFront.

Two halves, because the console URL and the URL of the API it calls each have to exist
before the other's consumer deploys:

- `ConsoleStack`, which deploys first, holds the bucket, the distribution and the built
  SPA. It publishes the console URL to SSM, where the use case's own stack reads it for
  its app client's callback URL and its API's CORS origin (`console_url`).
- `publish_config` runs in a stack that deploys after the API. It writes
  `aws-exports.json` into the console's bucket; `sign_in` builds the part of that file
  that signs in through the platform.

The SPA is built at asset staging (`npm ci` once, then `npm run build`, which must
write `build/`), and only for a stack the CDK CLI is bundling: `cdk ls` and a deploy
`--exclusively` of another stack skip it.

The use case keeps its own UI code. This module shares only the hosting, so a fix to
the CSP, the headers or the logging reaches every console that uses it.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess  # nosec B404 — fixed argv, no shell
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import aws_cdk as cdk
import jsii
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_lambda as _lambda
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from infra_utils.idp_group_guard import MAX_REFRESH_MINUTES
from infra_utils.use_case_context import UseCaseContext
from sap_kit.functions import log_group, uc_function

BUILD_EXCLUDE = ["node_modules", "build", ".vite", "*.log"]
CONFIG_FILE = "aws-exports.json"
INDEX_FILE = "index.html"
ENTRA_LOGIN = "https://login.microsoftonline.com"


def _own(name: str, key: str) -> str:
    """Where a console publishes, under the deployment's ssm_prefix."""
    return f"use-cases/{name}/{key}"


def csp(region: str, auth_domain_url: str, connect: Sequence[str] = ()) -> str:
    """The Content-Security-Policy every object is served with.

    `script-src 'self'` with no inline script is the point: an injected `<script>` or
    `onerror=` does not run, so nothing can read the token store. A pre-paint script
    (a theme, say) must therefore be a file. `style-src` keeps `'unsafe-inline'`
    because Radix appends a scroll-lock `<style>` at runtime. `connect-src` names each
    service by Region rather than `*.amazonaws.com`; the hosted sign-in domain is the
    platform's own. `connect` adds the use case's other origins, each formatted with
    `{region}`. Spell out a `wss:` source: not every browser lets an `https:` source
    match a WebSocket.
    """
    sources = [
        "'self'",
        f"https://*.execute-api.{region}.amazonaws.com",
        f"https://cognito-idp.{region}.amazonaws.com",
        auth_domain_url,
        *(c.format(region=region) for c in connect),
    ]
    return "; ".join(
        [
            "default-src 'self'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "font-src 'self'",
            "img-src 'self' data:",
            "connect-src " + " ".join(sources),
            "frame-ancestors 'none'",
            "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "upgrade-insecure-requests",
        ]
    )


# A client-side route has no file extension; anything with one is an object in the
# bucket. Rewriting only the former keeps a missing hashed chunk a 403 instead of an
# HTML page served as JavaScript.
SPA_REWRITE = """\
function handler(event) {
  var request = event.request;
  var last = request.uri.split('/').pop();
  if (last.indexOf('.') === -1) {
    request.uri = '/index.html';
  }
  return request;
}
"""


def source_hash(sources: Sequence[Path]) -> str:
    """Fingerprint of everything the build reads, so an unchanged SPA is not rebuilt."""
    h = hashlib.sha256()
    for path in sources:
        h.update(cdk.FileSystem.fingerprint(str(path), exclude=BUILD_EXCLUDE).encode())
    return h.hexdigest()


@jsii.implements(cdk.ILocalBundling)
class _NpmBuild:
    """Builds the SPA with the local npm; the Docker image is the fallback."""

    def __init__(self, frontend: Path):
        self.frontend = frontend

    def try_bundle(self, output_dir: str, _options) -> bool:
        npm = shutil.which("npm")
        if not npm:
            return False
        if not (self.frontend / "node_modules").is_dir():
            subprocess.run([npm, "ci"], cwd=self.frontend, check=True)  # nosec B603
        subprocess.run([npm, "run", "build"], cwd=self.frontend, check=True)  # nosec B603
        shutil.copytree(self.frontend / "build", output_dir, dirs_exist_ok=True)
        return True


def _spa_source(root: Path, frontend: str, sources: Sequence[Path]) -> s3deploy.ISource:
    return s3deploy.Source.asset(
        str(root),
        asset_hash=source_hash(sources),
        asset_hash_type=cdk.AssetHashType.CUSTOM,
        bundling=cdk.BundlingOptions(
            image=cdk.DockerImage.from_registry(
                "public.ecr.aws/docker/library/node:22"
            ),
            local=_NpmBuild(root / frontend),
            working_directory=f"/asset-input/{frontend}",
            command=[
                "bash",
                "-c",
                "npm ci && npm run build && cp -r build/. /asset-output/",
            ],
        ),
    )


#: Regions an account must opt in to. CloudFront's standard logging (legacy) cannot
#: deliver to a bucket in one, so the deploy would fail there.
# ponytail: a static list; move to standard logging (v2), which takes any Region, when a
# console must run in one of these.
OPT_IN_REGIONS = frozenset(
    {
        "af-south-1",
        "ap-east-1",
        "ap-east-2",
        "ap-south-2",
        "ap-southeast-3",
        "ap-southeast-4",
        "ap-southeast-5",
        "ap-southeast-6",
        "ap-southeast-7",
        "ca-west-1",
        "eu-central-2",
        "eu-south-1",
        "eu-south-2",
        "il-central-1",
        "me-central-1",
        "me-south-1",
        "mx-central-1",
    }
)


class ConsoleStack(cdk.Stack):
    """The console's bucket, distribution and built SPA.

    `name` is the use case's name; the SSM outputs go under `use-cases/<name>/`.
    `root` is the directory the build sees (the use case's folder), and `frontend` the
    SPA's folder inside it. `sources` are the folders the build reads, which decide
    when it reruns; they default to the SPA's folder. `connect` is passed to `csp`.

    The distribution serves only the static bundle. Every data call must go to the use
    case's API, which carries its own WebACL in production.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        ctx: UseCaseContext,
        name: str,
        root: Path,
        frontend: str = "frontend",
        sources: Sequence[Path] = (),
        connect: Sequence[str] = (),
        **kw,
    ):
        if ctx.region in OPT_IN_REGIONS:
            raise ValueError(
                f"{name}'s console logs CloudFront requests to an S3 bucket in "
                f"{ctx.region}, and CloudFront's standard logging (legacy) cannot "
                "deliver to a bucket in an opt-in Region: deploy the console from a "
                "Region enabled by default"
            )
        super().__init__(scope, id, **kw)
        retain = ctx.production
        # Direct mode signs in at Entra, and there is no Cognito domain to read.
        auth_domain_url = (
            ENTRA_LOGIN
            if ctx.platform.identity.mode == "direct"
            else ctx.ssm_value(self, "auth/domain-url")
        )

        access_logs = s3.Bucket(
            self,
            "HostingBucketAccessLogs",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            # S3 server access logging delivers only to an SSE-S3 bucket.
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            lifecycle_rules=[s3.LifecycleRule(expiration=cdk.Duration.days(90))],
            removal_policy=cdk.RemovalPolicy.RETAIN
            if retain
            else cdk.RemovalPolicy.DESTROY,
            auto_delete_objects=not retain,
        )
        # Unversioned: the bundle is rebuilt from source on every deploy, and prune
        # removes the previous one.
        bucket = s3.Bucket(
            self,
            "HostingBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            server_access_logs_bucket=access_logs,
            server_access_logs_prefix="hosting-bucket-access-logs/",
            removal_policy=cdk.RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        headers = cloudfront.ResponseHeadersPolicy(
            self,
            "SecurityHeaders",
            comment=f"{name} console: CSP and security headers",
            security_headers_behavior=cloudfront.ResponseSecurityHeadersBehavior(
                content_security_policy=cloudfront.ResponseHeadersContentSecurityPolicy(
                    content_security_policy=csp(self.region, auth_domain_url, connect),
                    override=True,
                ),
                content_type_options=cloudfront.ResponseHeadersContentTypeOptions(
                    override=True
                ),
                # What an older browser honours in place of frame-ancestors.
                frame_options=cloudfront.ResponseHeadersFrameOptions(
                    frame_option=cloudfront.HeadersFrameOption.DENY, override=True
                ),
                referrer_policy=cloudfront.ResponseHeadersReferrerPolicy(
                    referrer_policy=cloudfront.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
                    override=True,
                ),
                # No HSTS: this serves on the shared *.cloudfront.net certificate;
                # HSTS belongs with the custom domain an adopter brings.
            ),
        )

        self.distribution = cloudfront.Distribution(
            self,
            "Distribution",
            comment=f"{ctx.prefix} {name} console",
            default_root_object=INDEX_FILE,
            # The access-log bucket is ACL-enabled (ObjectWriter), which CloudFront
            # standard logging needs.
            enable_logging=True,
            log_bucket=access_logs,
            log_file_prefix="cloudfront/",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=headers,
                function_associations=[
                    cloudfront.FunctionAssociation(
                        event_type=cloudfront.FunctionEventType.VIEWER_REQUEST,
                        function=cloudfront.Function(
                            self,
                            "SpaRewrite",
                            code=cloudfront.FunctionCode.from_inline(SPA_REWRITE),
                            runtime=cloudfront.FunctionRuntime.JS_2_0,
                        ),
                    )
                ],
            ),
        )
        self.distribution.node.default_child.add_metadata(
            "checkov",
            {
                "skip": [
                    {
                        "id": "CKV_AWS_174",
                        "comment": "No aliases, so this serves on the default *.cloudfront.net "
                        "certificate, which pins TLSv1; CloudFront refuses a higher minimum "
                        "without a custom domain.",
                    },
                    {
                        "id": "CKV_AWS_68",
                        "comment": "A CloudFront WebACL must live in us-east-1. This serves only "
                        "the static bundle; every data call goes to the API, which has its own "
                        "WebACL under production.",
                    },
                ]
            },
        )
        # On a stack delete, emptying the log bucket must come after its writers are
        # gone: depending on the emptying custom resource makes the hosting bucket and
        # the distribution delete first. S3 and CloudFront still deliver some logs late,
        # which `deploy.sh destroy` handles by emptying the bucket and retrying.
        empty_logs = access_logs.node.try_find_child("AutoDeleteObjectsCustomResource")
        if empty_logs is not None:
            bucket.node.add_dependency(empty_logs)
            self.distribution.node.add_dependency(empty_logs)
        self.url = f"https://{self.distribution.distribution_domain_name}"

        # aws-exports.json belongs to publish_config, so prune leaves it. index.html is
        # published after the chunks it names, with no-cache: prune deletes the old
        # chunks, which a browser's cached index.html would request.
        source = _spa_source(root, frontend, sources or (root / frontend,))
        site = s3deploy.BucketDeployment(
            self,
            "Site",
            sources=[source],
            destination_bucket=bucket,
            exclude=[CONFIG_FILE, INDEX_FILE],
            prune=True,
            distribution=self.distribution,
            memory_limit=512,
        )
        index = s3deploy.BucketDeployment(
            self,
            "SiteIndex",
            sources=[source],
            destination_bucket=bucket,
            exclude=["*"],
            include=[INDEX_FILE],
            prune=False,
            cache_control=[s3deploy.CacheControl.no_cache()],
            distribution=self.distribution,
            memory_limit=512,
        )
        index.node.add_dependency(site)

        for key, value in (
            ("console-url", self.url),
            ("console-bucket", bucket.bucket_name),
            ("console-distribution-id", self.distribution.distribution_id),
        ):
            ssm.StringParameter(
                self,
                f"Out-{key}",
                parameter_name=f"{ctx.ssm_prefix}/{_own(name, key)}",
                string_value=value,
            )
        cdk.CfnOutput(self, "ConsoleUrl", value=self.url)


def console_url(stack: cdk.Stack, ctx: UseCaseContext, name: str) -> str:
    """The console's URL, from the console stack's SSM output."""
    return ctx.ssm_value(stack, _own(name, "console-url"))


def console_client(
    stack: cdk.Stack,
    ctx: UseCaseContext,
    *,
    name: str,
    pool: cognito.IUserPool,
    url: str,
    token_minutes: int = 5,
) -> cognito.UserPoolClient:
    """The console's app client on the platform's user pool (brokered identity only).

    A public client (no secret) for the authorization-code grant with PKCE, which
    signs in and out at the console's own `url`. It follows the platform's rules for a
    client on the shared pool: with a brokered IdP it lists only that IdP, so no
    password form bypasses corporate MFA; it has no sign-in flow that issues a token
    able to write `custom:idp_groups`; and when the IdP maps groups it may write that
    attribute but refreshes for `MAX_REFRESH_MINUTES` at most
    (`infra_utils/idp_group_guard.py`, which app.py runs over every template).
    """
    identity = ctx.platform.identity
    brokered_idp = identity.idp != "cognito"
    provider = (
        cognito.UserPoolClientIdentityProvider.custom(
            ctx.ssm_value(stack, "auth/idp-provider-name")
        )
        if brokered_idp
        else cognito.UserPoolClientIdentityProvider.COGNITO
    )
    client = cognito.UserPoolClient(
        stack,
        "ConsoleClient",
        user_pool=pool,
        user_pool_client_name=f"{ctx.prefix}-{name}-console",
        generate_secret=False,
        auth_flows=cognito.AuthFlow(user_srp=not brokered_idp),
        access_token_validity=cdk.Duration.minutes(token_minutes),
        id_token_validity=cdk.Duration.minutes(token_minutes),
        supported_identity_providers=[provider],
        o_auth=cognito.OAuthSettings(
            flows=cognito.OAuthFlows(authorization_code_grant=True),
            scopes=[
                cognito.OAuthScope.OPENID,
                cognito.OAuthScope.EMAIL,
                cognito.OAuthScope.PROFILE,
            ],
            callback_urls=[url],
            logout_urls=[url],
        ),
        prevent_user_existence_errors=True,
        write_attributes=(
            cognito.ClientAttributes()
            .with_standard_attributes(email=True, fullname=True)
            .with_custom_attributes("idp_groups")
            if identity.group_claim
            else None
        ),
        refresh_token_validity=(
            cdk.Duration.minutes(MAX_REFRESH_MINUTES) if identity.group_claim else None
        ),
    )
    # The shared domain serves managed login, which shows no page to a client without
    # a branding style. This one is Cognito's default look.
    cognito.CfnManagedLoginBranding(
        stack,
        "ConsoleBranding",
        user_pool_id=pool.user_pool_id,
        client_id=client.user_pool_client_id,
        use_cognito_provided_values=True,
    )
    return client


def sign_in(
    *, issuer_url: str, client_id: str, url: str, api_scope: str | None = None
) -> dict:
    """The sign-in half of aws-exports.json: OpenID Connect settings for the SPA.

    `api_scope` (direct mode) is the platform app's delegated scope. The SPA then asks
    for it, and `apiToken: access` tells it to send its access token, not its id
    token, to the use case's API.
    """
    return {
        "authority": issuer_url,
        "client_id": client_id,
        "redirect_uri": url,
        "post_logout_redirect_uri": url,
        "response_type": "code",
        "scope": f"openid email profile offline_access {api_scope}"
        if api_scope
        else "openid email profile",
        **({"apiToken": "access"} if api_scope else {}),
        "automaticSilentRenew": True,
    }


def publish_config(
    stack: cdk.Stack, ctx: UseCaseContext, *, name: str, config: dict
) -> None:
    """Write `config` into the console bucket as aws-exports.json.

    Call it from a stack that deploys after the console stack and after everything
    `config` names. The URL in it is `console_url(stack, ctx, name)`.
    """

    def read(key: str) -> str:
        return ctx.ssm_value(stack, _own(name, key))

    url = read("console-url")
    bucket = s3.Bucket.from_bucket_name(stack, "ConsoleBucket", read("console-bucket"))
    distribution = cloudfront.Distribution.from_distribution_attributes(
        stack,
        "ConsoleDistribution",
        distribution_id=read("console-distribution-id"),
        domain_name=cdk.Fn.select(2, cdk.Fn.split("/", url)),
    )
    s3deploy.BucketDeployment(
        stack,
        "ConsoleConfig",
        sources=[s3deploy.Source.json_data(CONFIG_FILE, config)],
        destination_bucket=bucket,
        prune=False,
        cache_control=[s3deploy.CacheControl.no_cache()],
        distribution=distribution,
        distribution_paths=[f"/{CONFIG_FILE}"],
    )


@dataclass(frozen=True)
class StarterConsole:
    """What `starter_console` built; `fn` is the API's function, for the use case's grants."""

    web: ConsoleStack
    url: str
    users_group: str
    client: cognito.UserPoolClient
    fn: _lambda.Function
    api: apigw.RestApi


def starter_console(
    app: Construct,
    stack: cdk.Stack,
    ctx: UseCaseContext,
    *,
    name: str,
    root: Path,
    routes: Sequence[str],
    api: str = "api",
    timeout: int = 30,
) -> StarterConsole:
    """A use case's console with sign-in and an API, around the use case's own code.

    The use case owns `root/frontend` (the SPA) and `root/<api>` (one function, which
    handles every route and runs `sap_kit/console_api.py`'s `admitted` first). This
    builds the rest:

    - the console stack, `<prefix>-uc-<name>-console`, which `stack` depends on;
    - in `stack`: the `<name>-users` group, the console's app client, the API (a GET per
      route, behind the pool's authorizer, with CORS for the console only), its URL at
      `use-cases/<name>/api-url`, and the console's `aws-exports.json`.

    Brokered identity (Cognito) only: under direct mode the API would need a token
    authorizer for Entra.
    """
    if ctx.platform.identity.mode == "direct":
        raise SystemExit(
            f"{name}: the starter console supports brokered identity (Cognito) only"
        )
    web = ConsoleStack(
        app,
        f"{ctx.prefix}-uc-{name}-console",
        ctx=ctx,
        name=name,
        root=root,
        env=ctx.cdk_env,
    )
    stack.add_stack_dependency(web)

    pool = cognito.UserPool.from_user_pool_id(
        stack, "Pool", ctx.ssm_value(stack, "auth/user-pool-id")
    )
    group = f"{name}-users"
    cognito.CfnUserPoolGroup(
        stack,
        "UsersGroup",
        user_pool_id=pool.user_pool_id,
        group_name=group,
        description=f"{name}: may use the console",
    )
    url = console_url(stack, ctx, name)
    client = console_client(stack, ctx, name=name, pool=pool, url=url)

    fn = uc_function(
        stack,
        "Api",
        ctx,
        root / api,
        timeout=timeout,
        environment={
            "PROJECT_NAME": ctx.project,
            "ENVIRONMENT": ctx.environment,
            "USE_CASE": name,
            "CONSOLE_CLIENT_ID": client.user_pool_client_id,
            "USERS_GROUP": group,
            "CONSOLE_URL": url,
        },
    )
    rest = apigw.RestApi(
        stack,
        "ConsoleApi",
        description=f"{name} console API",
        cloud_watch_role=False,
        # A browser preflights each path, so every resource answers OPTIONS.
        default_cors_preflight_options=apigw.CorsOptions(
            allow_origins=[url],
            allow_methods=["GET", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization"],
        ),
        deploy_options=apigw.StageOptions(
            stage_name="prod",
            throttling_rate_limit=20,
            throttling_burst_limit=40,
            metrics_enabled=True,
            tracing_enabled=True,
            access_log_destination=apigw.LogGroupLogDestination(
                log_group(stack, "ConsoleApiAccessLogs", ctx)
            ),
            access_log_format=apigw.AccessLogFormat.json_with_standard_fields(
                caller=True,
                http_method=True,
                ip=True,
                protocol=True,
                request_time=True,
                resource_path=True,
                response_length=True,
                status=True,
                user=True,
            ),
        ),
    )
    # The authorizer's 401 never reaches the function, so without these it carries no
    # CORS header and the browser reads an expired token as a network failure.
    for kind, response_type in (
        ("4xx", apigw.ResponseType.DEFAULT_4_XX),
        ("5xx", apigw.ResponseType.DEFAULT_5_XX),
    ):
        rest.add_gateway_response(
            f"Default{kind}",
            type=response_type,
            response_headers={
                "Access-Control-Allow-Origin": f"'{url}'",
                "Vary": "'Origin'",
            },
        )
    authorizer = apigw.CognitoUserPoolsAuthorizer(
        stack, "Authorizer", cognito_user_pools=[pool]
    )
    integration = apigw.LambdaIntegration(fn)
    for path in routes:
        rest.root.add_resource(path).add_method(
            "GET",
            integration,
            authorizer=authorizer,
            authorization_type=apigw.AuthorizationType.COGNITO,
        )
    ssm.StringParameter(
        stack,
        "Out-api-url",
        parameter_name=f"{ctx.ssm_prefix}/{_own(name, 'api-url')}",
        string_value=rest.url,
    )
    cdk.CfnOutput(stack, "ApiUrl", value=rest.url)
    publish_config(
        stack,
        ctx,
        name=name,
        config={
            **sign_in(
                issuer_url=ctx.ssm_value(stack, "auth/issuer-url"),
                client_id=client.user_pool_client_id,
                url=url,
            ),
            "apiUrl": rest.url,
            "name": name,
        },
    )
    return StarterConsole(web, url, group, client, fn, rest)

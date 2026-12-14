# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Generates the two architecture diagrams in this folder, and ../three-parts, as draw.io files.

    python3 build.py
    drawio -x -f png -e -s 2 -b 16 -o ../three-parts.drawio.png ../three-parts.drawio
    drawio -x -f png -e -s 2 -b 16 -o architecture.light.drawio.png architecture.light.drawio
    drawio -x -f png -e -s 2 -b 16 -o architecture-production.drawio.png architecture-production.drawio

A use case can draw its own figures on these: SAP exception handling's docs/diagrams/build.py
loads this file and fades everything but its own path (D.dim).

The quickstart diagram is the base. The production diagram is the same base with the bands
production opens, so the two stay aligned. Each PNG embeds its diagram, so a small edit can
also be made in draw.io directly. icons.json holds the AWS icon styles.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
IC = json.loads((HERE / "icons.json").read_text())
WHITE_ICON = "sketch=0;outlineConnect=0;gradientColor=none;strokeColor=#232F3E;fillColor=#ffffff;dashed=0;html=1;aspect=fixed;shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{}"
ICON = {
    "gateway": IC["three:c22"],
    "runtime": IC["three:c24"],
    "identity": IC["three:c26"],
    "memory": IC["three:c28"],
    "observability": IC["three:c30"],
    "policy": IC["three:c32"],
    "mcp": IC["three:c18"],
    "check": IC["three:c14"],
    "kcheck": IC["three:k2"],
    "kb": IC["three:k6"],
    "bedrock": IC["three:cl3"],
    "kiro": IC["three:c36"],
    "lambda": IC["archi:poller"],
    "dynamodb": IC["archi:cases"],
    "sqs": IC["archi:fifo"],
    "s3": IC["archi:packs"],
    "cloudfront": IC["archi:cf"],
    "eventbridge": IC["archi:fifo"].replace(
        "resIcon=mxgraph.aws4.sqs", "resIcon=mxgraph.aws4.eventbridge"
    ),
    **{
        k: f"sketch=0;outlineConnect=0;dashed=0;html=1;aspect=fixed;strokeColor=#ffffff;fillColor={c};"
        f"shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{r};"
        for k, r, c in [
            ("ses", "simple_email_service", "#DD344C"),
            ("aurora", "aurora", "#C925D1"),
            ("cloudtrail", "cloudtrail", "#E7157B"),
            ("kms", "key_management_service", "#DD344C"),
            ("cloudwatch", "cloudwatch_2", "#E7157B"),
            ("sns", "sns", "#E7157B"),
            ("waf", "waf", "#DD344C"),
        ]
    },
    "users": WHITE_ICON.format("users"),
    "documents": WHITE_ICON.format("documents"),
}
INK, MUTED, LINE, BLUE = "#232F3E", "#5F6B7A", "#545B64", "#0972D3"
FONT = "fontFamily=Helvetica;"
LABEL_H = 50


class D:
    def __init__(self):
        self.root = ET.Element(
            "mxGraphModel", {"grid": "0", "page": "0", "background": "#FFFFFF"}
        )
        self.r = ET.SubElement(self.root, "root")
        ET.SubElement(self.r, "mxCell", id="0")
        ET.SubElement(self.r, "mxCell", id="1", parent="0")
        self.n = 0
        self.mid = {}  # icon box id -> y fraction of the icon's centre
        self.img = {}  # icon box id -> the icon itself, which horizontal wires attach to
        self.parts = {}  # icon box id -> every cell drawn for it
        self.frame = set()  # the account and the rows, never faded

    def v(self, style, x, y, w, h, value="", connectable=True):
        self.n += 1
        id = f"v{self.n}"
        c = ET.SubElement(
            self.r, "mxCell", id=id, value=value, style=style, vertex="1", parent="1"
        )
        if not connectable:
            c.set("connectable", "0")
        ET.SubElement(
            c,
            "mxGeometry",
            x=str(x),
            y=str(y),
            width=str(w),
            height=str(h),
            **{"as": "geometry"},
        )
        return id

    def group(self, x, y, w, h, title, sub="", dashed=False, strong=False):
        st = (
            f"rounded=0;html=1;whiteSpace=wrap;fillColor=#FAFAFA;strokeColor={BLUE if strong else '#879196'};"
            f"strokeWidth={3 if strong else 1.5};dashed={1 if dashed else 0};verticalAlign=top;align=left;"
            f"spacingLeft=12;spacingTop=6;fontSize=15;fontColor={INK};{FONT}"
        )
        val = f"<b>{title}</b>" + (
            f'&nbsp;&nbsp;<span style="font-size:12px;color:{MUTED}"><i>{sub}</i></span>'
            if sub
            else ""
        )
        id = self.v(st, x, y, w, h, val)
        self.frame.add(id)
        return id

    def aws(self, x, y, w, h):
        st = (
            f"shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_aws_cloud_alt;strokeColor={INK};fillColor=none;"
            f"verticalAlign=top;align=left;spacingLeft=30;fontColor={INK};fontSize=14;html=1;whiteSpace=wrap;{FONT}"
        )
        self.frame.add(self.v(st, x, y, w, h, "AWS account"))

    def box(self, x, y, w, h, title, sub="", dashed=False, strong=False, size=14):
        st = (
            f"rounded=1;arcSize=4;html=1;whiteSpace=wrap;fillColor=#FFFFFF;strokeColor={BLUE if strong else '#879196'};"
            f"strokeWidth={3 if strong else 1.5};dashed={1 if dashed else 0};verticalAlign=middle;align=center;"
            f"spacing=8;fontSize={size};fontColor={INK};{FONT}"
        )
        val = f"<b>{title}</b>" + (
            f'<br><span style="font-size:12px;color:{MUTED}">{sub}</span>'
            if sub
            else ""
        )
        return self.v(st, x, y, w, h, val)

    def icon(self, kind, cx, cy, name, sub="", size=56, lw=140):
        """An icon with its label under it. Edges attach to an invisible box around both,
        so a wire leaving the bottom starts below the label, never through it."""
        top = cy - size / 2
        box = self.v(
            "rounded=0;fillColor=none;strokeColor=none;html=1;",
            cx - lw / 2,
            top,
            lw,
            size + LABEL_H,
        )
        self.img[box] = self.v(
            ICON[kind] + ";labelBackgroundColor=none;",
            cx - size / 2,
            top,
            size,
            size,
            "",
        )
        val = name + (
            f'<br><span style="font-size:12px;color:{MUTED}">{sub}</span>'
            if sub
            else ""
        )
        self.v(
            f"text;html=1;whiteSpace=wrap;align=center;verticalAlign=top;fontSize=13;fontColor={INK};{FONT}",
            cx - lw / 2,
            top + size + 4,
            lw,
            LABEL_H - 4,
            val,
            connectable=False,
        )
        self.mid[box] = round((size / 2) / (size + LABEL_H), 3)
        self.parts[box] = [box, self.img[box], f"v{self.n}"]
        return box

    def side_icon(self, kind, cx, cy, name, sub="", size=44, lw=120):
        """An icon with its label to its left, for a corner where a label below has no room."""
        img = self.v(ICON[kind], cx - size / 2, cy - size / 2, size, size, "")
        val = name + (
            f'<br><span style="font-size:12px;color:{MUTED}">{sub}</span>'
            if sub
            else ""
        )
        t = self.v(
            f"text;html=1;whiteSpace=wrap;align=right;verticalAlign=middle;fontSize=13;fontColor={INK};{FONT}",
            cx - size / 2 - lw - 6,
            cy - 24,
            lw,
            48,
            val,
            connectable=False,
        )
        self.img[img] = img
        self.parts[img] = [img, t]
        return img

    def grow(self, y0, dy):
        """Open a horizontal band at y0: everything below moves down, anything spanning y0 gets taller."""
        for g in self.r.iter("mxGeometry"):
            if g.get("relative") == "1":
                for p in g.iter("mxPoint"):
                    if float(p.get("y")) >= y0:
                        p.set("y", str(float(p.get("y")) + dy))
                continue
            y, h = float(g.get("y")), float(g.get("height"))
            if y >= y0:
                g.set("y", str(y + dy))
            elif y + h > y0:
                g.set("height", str(h + dy))

    def tag(self, x, y, text="VPC"):
        return self.v(
            "rounded=1;arcSize=30;html=1;fillColor=#FFFFFF;strokeColor=#8C4FFF;strokeWidth=1.5;"
            f"fontColor=#8C4FFF;fontStyle=1;fontSize=11;{FONT}",
            x,
            y,
            36,
            18,
            text,
            connectable=False,
        )

    def dim(self, *keep):
        """Fade everything not in keep, so a figure can follow one path while the rest of the
        architecture stays in place. The account and the rows never fade."""
        ids = set()
        for k in keep:
            ids.update(self.parts.get(k, [k]))
        for c in self.r.iter("mxCell"):
            st = c.get("style") or ""
            if st and c.get("id") not in ids and c.get("id") not in self.frame:
                c.set("style", st + "opacity=22;textOpacity=22;")

    def legend(self, x, y):
        return self.v(
            "rounded=1;arcSize=6;fillColor=none;strokeColor=#879196;strokeWidth=1.5;dashed=1;html=1;"
            f"whiteSpace=wrap;align=center;verticalAlign=middle;fontSize=12;fontColor={MUTED};{FONT}",
            x,
            y,
            170,
            44,
            "Dashed: optional,<br>the rest works without it",
            connectable=False,
        )

    def optional(self, id, pad=6, pady=6):
        """A dashed outline around an item production does not require."""
        gs = [
            c.find("mxGeometry")
            for c in self.r.iter("mxCell")
            if c.get("id") in self.parts.get(id, [id])
        ]
        x0 = min(float(g.get("x")) for g in gs) - pad
        y0 = min(float(g.get("y")) for g in gs) - pady
        x1 = max(float(g.get("x")) + float(g.get("width")) for g in gs) + pad
        y1 = max(float(g.get("y")) + float(g.get("height")) for g in gs) + pady
        return self.v(
            "rounded=1;arcSize=6;fillColor=none;strokeColor=#879196;strokeWidth=1.5;dashed=1;html=1;",
            x0,
            y0,
            x1 - x0,
            y1 - y0,
            connectable=False,
        )

    def y(self, id, default=0.5):
        return self.mid.get(id, default)

    def e(
        self,
        a,
        b,
        label="",
        dashed=False,
        pts=(),
        ex=None,
        en=None,
        thin=False,
        h=None,
        jump=False,
    ):
        """h='r' joins a's right face to b's left face at icon height; h='l' the other way."""
        if h in ("r", "l"):
            a, b = self.img.get(a, a), self.img.get(b, b)
            ex = ex or ((1, 0.5) if h == "r" else (0, 0.5))
            en = en or ((0, 0.5) if h == "r" else (1, 0.5))
        if h == "v":
            ex, en = ex or (0.5, 1), en or (0.5, 0)
        self.n += 1
        st = (
            f"edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=open;endFill=0;endSize=9;"
            f"strokeWidth={1.5 if thin else 2};strokeColor={LINE};dashed={1 if dashed else 0};"
            f"fontSize=12;fontColor={MUTED};labelBackgroundColor=#FFFFFF;{FONT}"
        )
        if jump:
            st += "jumpStyle=arc;jumpSize=12;"
        if ex:
            st += f"exitX={ex[0]};exitY={ex[1]};exitDx=0;exitDy=0;"
        if en:
            st += f"entryX={en[0]};entryY={en[1]};entryDx=0;entryDy=0;"
        c = ET.SubElement(
            self.r,
            "mxCell",
            id=f"e{self.n}",
            value=label,
            style=st,
            edge="1",
            parent="1",
            source=a,
            target=b,
        )
        g = ET.SubElement(c, "mxGeometry", relative="1", **{"as": "geometry"})
        if pts:
            arr = ET.SubElement(g, "Array", **{"as": "points"})
            for x, y in pts:
                ET.SubElement(arr, "mxPoint", x=str(x), y=str(y))
        return f"e{self.n}"

    def step(self, n, cx, cy):
        self.v(
            f"ellipse;html=1;fillColor={INK};strokeColor=none;fontColor=#FFFFFF;fontStyle=1;fontSize=13;{FONT}",
            cx - 13,
            cy - 13,
            26,
            26,
            str(n),
            connectable=False,
        )

    def pin(self, letter, cx, cy):
        self.v(
            f"rounded=1;arcSize=20;html=1;fillColor={BLUE};strokeColor=none;fontColor=#FFFFFF;fontStyle=1;fontSize=12;{FONT}",
            cx - 11,
            cy - 11,
            22,
            22,
            letter,
            connectable=False,
        )

    def save(self, path):
        ET.ElementTree(self.root).write(path, encoding="unicode")


def outside(d, people_sub, ky=818):
    ppl = d.icon("users", 120, 165, "People", people_sub, lw=190)
    ai = d.icon("kiro", 120, 405, "AI assistants", "Kiro, Claude Code", lw=190)
    sap = d.box(1300, 588, 200, 84, "SAP systems", "SAP S/4HANA or SAP ECC")
    docs = d.icon(
        "documents",
        1400,
        ky,
        "Company documents",
        "SharePoint Online or Amazon S3",
        lw=190,
        size=48,
    )
    return ppl, ai, sap, docs


def layers(d, check_sub, check_x, kx, sap_h=175):
    d.group(
        290,
        560,
        940,
        sap_h,
        "SAP layer",
        "refuses any call that no use case has claimed",
    )
    chk = d.icon("check", check_x, 630, "SAP access check", check_sub, lw=180)
    mcp = d.icon(
        "mcp", 1060, 630, "AWS for SAP MCP Server", "One per SAP system", lw=170
    )
    ky = 560 + sap_h + 30
    d.group(
        290,
        ky,
        940,
        135,
        "Knowledge layer",
        "optional, works the same way",
        dashed=True,
    )
    kchk = d.icon("kcheck", kx, ky + 53, "Knowledge access check", lw=170, size=48)
    kb = d.icon("kb", 1150, ky + 53, "Amazon Bedrock Knowledge Bases", lw=150, size=48)
    return chk, mcp, kchk, kb


SAP_H = 240
GW_H = 170
KY = 560 + SAP_H + 30 + 53


def base(d):
    """The accelerator's L300, with SAP exception handling as the use case. Every
    use-case diagram starts from it, so each one shows where it sits on the platform."""
    d.aws(260, 20, 1000, 560 + SAP_H + 30 + 135 + 20 - 20)
    n = {}
    d.group(
        290,
        60,
        720,
        215,
        "SAP exception handling",
        "the business process agents example",
    )
    n["app"] = d.icon(
        "cloudfront", 345, 165, "Business Operations app", lw=100, size=48
    )
    n["procs"] = d.icon(
        "s3", 455, 165, "Procedures", "The agent follows them", lw=110, size=48
    )
    n["start"] = d.icon("lambda", 580, 165, "Starts the agent", lw=110, size=48)
    n["q"] = d.icon("sqs", 710, 165, "Work queue", lw=110, size=48)
    n["cases"] = d.icon(
        "dynamodb", 835, 165, "Cases", "One per SAP exception", lw=120, size=48
    )
    n["find"] = d.icon(
        "lambda",
        955,
        165,
        "Finds new SAP exceptions",
        "On a schedule, or on an SAP event",
        lw=100,
        size=48,
    )
    n["yours"] = d.box(
        1035,
        180,
        195,
        85,
        "Your use case",
        "Its own agent, data and app, plugged in at A to E",
        strong=True,
        size=15,
    )

    d.group(
        290,
        305,
        940,
        225,
        "Platform",
        "on Amazon Bedrock AgentCore, shared by every use case",
    )
    n["id"] = d.icon(
        "identity", 365, 395, "Identity", "Sign-in for people and agents", lw=130
    )
    n["rt"] = d.icon(
        "runtime",
        580,
        395,
        "Runtime",
        "Runs your agent. Only your use case can start it",
        lw=120,
    )
    gw = d.v(
        f"rounded=0;html=1;fillColor=#FFFFFF;strokeColor={LINE};strokeWidth=2;verticalAlign=top;align=left;"
        f"spacingLeft=58;spacingTop=12;fontSize=14;fontColor={INK};{FONT}",
        670,
        335,
        230,
        170,
        '<b>Gateway</b><br><span style="font-size:12px;color:#5F6B7A">Checks every call</span>',
    )
    gi = d.v(ICON["gateway"], 682, 343, 42, 42, connectable=False)
    n["gw"] = gw
    d.parts[gw] = [gw, gi]
    n["runchecks"] = d.box(685, 400, 200, 40, "Your run checks", size=13)
    n["policy"] = d.box(685, 452, 200, 40, "Policy", size=13)
    n["mem"] = d.icon("memory", 995, 395, "Memory", lw=90)
    n["obs"] = d.icon(
        "observability", 1100, 395, "Observability", "Audit and monitoring", lw=110
    )
    n["br"] = d.icon("bedrock", 1195, 395, "Amazon Bedrock", "Models", lw=80)

    n["chk"], n["mcp"], n["kchk"], n["kb"] = layers(
        d, "Which use case may read or change which SAP system", 785, 950, SAP_H
    )
    n["bus"] = d.side_icon(
        "eventbridge", 1200, 740, "SAP events", "Amazon EventBridge, optional", lw=200
    )
    n["ppl"], n["ai"], n["sap"], n["docs"] = outside(
        d, "Process owners and approvers", KY
    )
    return n


def wires(d, n):
    w = {}
    w["ppl"] = d.e(n["ppl"], n["app"], h="r")
    w["find-cases"] = d.e(n["find"], n["cases"], thin=True, h="l")
    w["cases-q"] = d.e(n["cases"], n["q"], thin=True, h="l")
    w["q-start"] = d.e(n["q"], n["start"], thin=True, h="l")
    w["start"] = d.e(n["start"], n["rt"], thin=True, h="v")
    w["rt"] = d.e(n["rt"], n["gw"], h="r", en=(0, round(60 / GW_H, 3)))
    w["yours"] = d.e(
        n["yours"], n["gw"], ex=(0.5, 1), pts=[(1132, 300), (860, 300)], en=(0.826, 0)
    )
    w["gw"] = d.e(n["gw"], n["chk"], h="v")
    w["chk"] = d.e(n["chk"], n["mcp"], h="r")
    w["mcp"] = d.e(n["mcp"], n["sap"], h="r", en=(0, 0.5))
    w["read"] = d.e(
        d.img[n["find"]],
        n["sap"],
        "Reads SAP directly, as the service account",
        dashed=True,
        ex=(0.5, 0),
        pts=[(955, 42), (1400, 42)],
        en=(0.5, 0),
    )
    w["ai"] = d.e(
        n["ai"],
        n["gw"],
        "Tool calls",
        dashed=True,
        h="r",
        pts=[(240, 395), (240, 290), (720, 290)],
        en=(0.217, 0),
    )
    w["kn"] = d.e(
        n["gw"],
        n["kchk"],
        dashed=True,
        ex=(1, round(135 / GW_H, 3)),
        pts=[(950, 470)],
        en=(0.5, 0),
    )
    w["kb"] = d.e(n["kchk"], n["kb"], dashed=True, h="r")
    w["sync"] = d.e(n["docs"], n["kb"], "Sync", dashed=True, h="l")
    w["sap-bus"] = d.e(
        n["sap"],
        n["bus"],
        "Events",
        dashed=True,
        ex=(0.3, 1),
        pts=[(1360, 790), (1200, 790)],
        en=(0.5, 1),
    )
    w["bus-find"] = d.e(
        n["bus"],
        d.img[n["find"]],
        dashed=True,
        ex=(1, 0.5),
        pts=[(1245, 740), (1245, 165)],
        en=(1, 0.5),
        jump=True,
    )
    return w


def three_parts():
    """The level above the quickstart: the same rows and positions, one icon per service."""
    d = D()
    d.aws(260, 20, 1000, 900)
    uc = d.group(
        290,
        60,
        940,
        215,
        "Use cases",
        "each one is a business process, with its own agent",
    )
    d.box(
        320, 115, 230, 120, "Starter example", "Reads SAP, changes nothing", dashed=True
    )
    yours = d.box(
        645,
        115,
        230,
        120,
        "Your use case",
        "Your business process: its agent, its data, its app",
        strong=True,
        size=15,
    )
    d.box(
        970,
        115,
        230,
        120,
        "SAP exception handling",
        "Complete example: clears blocked invoices",
        dashed=True,
    )
    d.group(
        290,
        305,
        940,
        225,
        "Platform",
        "on Amazon Bedrock AgentCore, shared by every use case",
    )
    d.icon("runtime", 340, 395, "Runtime", "Runs agents", lw=110)
    d.icon("identity", 460, 395, "Identity", "Sign-in", lw=110)
    d.icon("memory", 580, 395, "Memory", lw=100)
    gw = d.icon("gateway", 760, 395, "<b>Gateway</b>", "Checks every call", lw=130)
    d.icon("policy", 960, 395, "Policy", "Who may call which tool", lw=110)
    d.icon("observability", 1075, 395, "Observability", "Audit and monitoring", lw=120)
    d.icon("bedrock", 1185, 395, "Amazon Bedrock", "Models", lw=90)
    chk, mcp, kchk, kb = layers(d, "Only what a use case claimed", 760, 880)
    ppl, ai, sap, docs = outside(
        d, "In a use case's app, such as the Business Operations app"
    )
    d.e(ppl, uc, h="r", en=(0, 0.486))
    d.e(yours, gw, h="v")
    d.e(gw, chk, h="v")
    d.e(chk, mcp, h="r")
    d.e(mcp, sap, h="r", en=(0, 0.5))
    d.e(
        ai,
        gw,
        "Tool calls",
        dashed=True,
        h="r",
        pts=[(240, 395), (240, 290), (670, 290), (670, 395)],
    )
    d.e(d.img[gw], kchk, dashed=True, ex=(1, 0.5), pts=[(880, 395)], en=(0.5, 0))
    d.e(kchk, kb, dashed=True, h="r")
    d.e(docs, kb, "Sync", dashed=True, h="l")
    d.legend(40, 860)
    for i, (a, b) in enumerate(
        [(240, 145), (785, 287), (785, 540), (915, 612), (1272, 612)], 1
    ):
        d.step(i, a, b)
    d.save(HERE.parent / "three-parts.drawio")


def quickstart_base():
    global GW_H
    GW_H = 170
    d = D()
    n = base(d)
    w = wires(d, n)
    x = {"opt": d.optional(n["bus"], pady=-3), "legend": d.legend(40, 900)}
    return d, n, w, x


def quickstart():
    d, *_ = quickstart_base()
    d.step(1, 270, 140)
    d.step(2, 655, 372)
    d.step(3, 810, 538)
    d.step(4, 905, 612)
    d.step(5, 1272, 612)
    d.pin("A", 612, 365)
    d.pin("B", 893, 342)
    d.pin("C", 397, 365)
    d.pin("D", 878, 472)
    d.pin("E", 816, 600)
    d.save(HERE / "architecture.light.drawio")


def relabel(d, box, name, sub):
    """Change an icon's label in place."""
    t = d.parts[box][-1]
    for c in d.r.iter("mxCell"):
        if c.get("id") == t:
            c.set(
                "value",
                name
                + (
                    f'<br><span style="font-size:12px;color:{MUTED}">{sub}</span>'
                    if sub
                    else ""
                ),
            )


D1, D2, D3 = (
    115,
    105,
    205,
)  # the bands production opens: use-case line 2, platform line 2, audit row


def production():
    global GW_H
    GW_H = 170 + D2
    d = D()
    n = base(d)
    w = wires(d, n)
    d.grow(270, D1)
    d.grow(612, D2)
    d.grow(1195, D3)
    o = D1 + D2  # how far the SAP and knowledge rows moved
    x = {}
    relabel(d, n["id"], "Identity", "Sign-in through your company's identity provider")
    relabel(d, n["obs"], "Observability", "Traces and logs")
    relabel(d, n["br"], "Amazon Bedrock", "Models and guardrail")
    relabel(
        d,
        n["mcp"],
        "AWS for SAP MCP Server",
        "Signs in to SAP as the service account, or as the person",
    )
    for c in d.r.iter("mxCell"):
        if c.get("id") == n["policy"]:
            c.set("value", "<b>Policy</b>, enforced")
    x["guard"] = d.box(685, 619, 200, 40, "Personal data guardrail", size=13)
    # use case, line 2
    x["ses"] = d.icon("ses", 345, 300, "Email to people", "Amazon SES", lw=110, size=48)
    x["waf"] = d.icon(
        "waf", 460, 300, "Web firewall", "AWS WAF, on the app's API", lw=110, size=48
    )
    x["contain"] = d.icon(
        "lambda",
        710,
        300,
        "Containment",
        "Stops unattended runs on an alarm",
        lw=130,
        size=48,
    )
    x["ak"] = d.icon(
        "aurora",
        855,
        300,
        "Agent knowledge",
        "Vendor risk, precedent",
        lw=140,
        size=48,
    )
    w["email"] = d.e(
        d.img[x["ses"]],
        n["ppl"],
        "Email",
        thin=True,
        ex=(0, 0.5),
        pts=[(120, 300)],
        en=(0.5, 1),
    )
    w["pause"] = d.e(
        x["contain"], n["q"], "Pauses", thin=True, h="v", ex=(0.5, 0), en=(0.5, 1)
    )
    # platform, line 2
    x["pgw"] = d.icon(
        "gateway",
        380,
        660,
        "Gateway for people",
        "For people's own AI tools",
        lw=156,
    )
    x["a2a"] = d.icon("runtime", 580, 660, "More agents", "Agent to agent", lw=120)
    # company sign-in, outside
    x["idp"] = d.box(
        30, 660, 180, 80, "Company sign-in", "Microsoft Entra ID, Okta or Ping"
    )
    w["idp"] = d.e(
        x["idp"],
        d.img[n["id"]],
        ex=(1, 0.5),
        pts=[(250, 700), (250, 395 + D1)],
        en=(0, 0.5),
    )
    # network
    x["vpc"] = [d.tag(532, 395 + D1 - 40), d.tag(1012, 630 + o - 40), d.tag(907, 128)]
    # audit and alarms row
    top = 560 + SAP_H + 30 + 135 + 30 + o
    d.group(290, top, 940, 170, "Audit and alarms", "on in production")
    cy = top + 62
    x["kms"] = d.icon("kms", 350, cy, "Key", "Encrypts the audit log", lw=110, size=48)
    x["trail"] = d.icon(
        "cloudtrail",
        480,
        cy,
        "AWS CloudTrail",
        "Records every API call",
        lw=120,
        size=48,
    )
    x["alerts"] = d.icon(
        "eventbridge",
        630,
        cy,
        "Sensitive-call alerts",
        "Amazon EventBridge",
        lw=130,
        size=48,
    )
    x["ops"] = d.icon("sns", 790, cy, "Ops alerts", "Amazon SNS", lw=110, size=48)
    x["alarms"] = d.icon(
        "cloudwatch",
        950,
        cy,
        "Alarms and dashboard",
        "Amazon CloudWatch",
        lw=130,
        size=48,
    )
    x["oper"] = d.icon("users", 1400, cy, "Operators", "Alerts by email", lw=150)
    w["trail"] = d.e(x["trail"], x["alerts"], thin=True, h="r")
    w["alerts"] = d.e(x["alerts"], x["ops"], thin=True, h="r")
    w["alarms"] = d.e(x["alarms"], x["ops"], thin=True, h="l")
    w["oper"] = d.e(
        x["ops"],
        d.img[x["oper"]],
        ex=(0.5, 1),
        pts=[(790, top + 158), (1330, top + 158), (1330, cy)],
        en=(0, 0.5),
        thin=True,
    )
    # what production does not require: dashed, as the knowledge layer is
    relabel(d, n["bus"], "SAP events", "Amazon EventBridge")
    x["opt"] = [d.optional(i) for i in (x["pgw"], x["a2a"], x["ak"])]
    x["opt"].append(d.optional(n["bus"], pady=-3))
    x["opt"].append(d.optional(x["ses"], pad=-4))
    x["vpc"].append(d.tag(807, 267))
    lt = top + 40
    x["legend"] = d.legend(40, lt)
    return d, n, w, x


def prod_platform():
    d, *_ = production()
    t = top_of(d)
    S = [
        (232, 680),
        (515, 479),
        (655, 587),
        (655, 639),
        (1165, 480),
        (1210, t + 25),
        (822, t + 34),
        (745, 285),
        (310, 270),
        (425, 270),
    ]
    for i, (a, b) in enumerate(S, 1):
        d.step(i, a, b)
    d.save(HERE / "architecture-production.drawio")


def top_of(d):
    return 560 + SAP_H + 30 + 135 + 30 + D1 + D2


if __name__ == "__main__":
    three_parts()
    quickstart()
    prod_platform()

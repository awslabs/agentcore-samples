"""Build docs/images/how-it-works.svg, the source of the README architecture image, from the AWS
Architecture Icons package. Icons are inlined as nested <svg> elements (ids prefixed per use), so the
output SVG is self-contained. Export how-it-works.png from the SVG at 2x with any SVG viewer or converter.
    python build_how_it_works.py <icon package dir> <output dir>
"""

import html
import pathlib
import re
import sys

PKG = pathlib.Path(sys.argv[1])
OUT = pathlib.Path(sys.argv[2])

ICONS = {
    "user": "Resource-Icons_07312026/Res_General-Icons/Res_48_Light/Res_User_48_Light.svg",
    "agentcore": "Architecture-Service-Icons_07312026/Arch_Artificial-Intelligence/48/Arch_Amazon-Bedrock-AgentCore_48.svg",
    "lambda": "Architecture-Service-Icons_07312026/Arch_Compute/48/Arch_AWS-Lambda_48.svg",
    "dynamodb": "Architecture-Service-Icons_07312026/Arch_Databases/48/Arch_Amazon-DynamoDB_48.svg",
}

W, H = 1535, 450
ICON = 64
INK, MUTED, LINE, DENY = "#16191f", "#545b64", "#545b64", "#d13212"
FONT = "Amazon Ember, Helvetica Neue, Helvetica, Arial, sans-serif"

# Columns on the main row (y = row 1); Policy is a decision point, not an icon box.
Y1, Y2 = 120, 320
NODES = {
    "app": (95, Y1, "user", ["Buyer and your app", "(./run.sh in the demo)"]),
    "rt": (385, Y1, "agentcore", ["Agent on", "AgentCore Runtime"]),
    "gw": (615, Y1, "agentcore", ["AgentCore Gateway"]),
    "pol": (835, Y1, "agentcore", ["AgentCore Policy", "(Cedar)"]),
    "fn": (1065, Y1, "lambda", ["Tool Lambda", "cart and checkout"]),
    "pay": (1295, Y1, "agentcore", ["AgentCore Payments"]),
    "db": (1065, Y2, "dynamodb", ["DynamoDB", "carts"]),
}
TERMINALS = {  # text-only end states
    "err": (835, Y2, ["Error to the agent", "the tool never runs"], DENY),
    "done": (1455, Y1, ["Intent", "CREATED"], INK),
}


def icon_svg(kind, x, y, uid):
    raw = (PKG / ICONS[kind]).read_text()
    raw = re.sub(r"<\?xml[^>]*\?>", "", raw)
    raw = re.sub(r"<title>.*?</title>", "", raw, flags=re.DOTALL)
    vb = re.search(r'viewBox="([^"]+)"', raw).group(1)
    inner = re.sub(r"^\s*<svg[^>]*>", "", raw.strip(), count=1)
    inner = re.sub(r"</svg>\s*$", "", inner)
    # Namespace ids so repeated icons don't collide.
    ids = set(re.findall(r'id="([^"]+)"', inner))
    for i in sorted(ids, key=len, reverse=True):
        inner = inner.replace(f'id="{i}"', f'id="{uid}-{i}"').replace(f"url(#{i})", f"url(#{uid}-{i})")
    return f'<svg x="{x - ICON / 2}" y="{y - ICON / 2}" width="{ICON}" height="{ICON}" viewBox="{vb}">{inner}</svg>'


def text_lines(x, y, lines, color=INK, size=17, bold_first=True):
    out = []
    for i, line in enumerate(lines):
        weight = "600" if (i == 0 and bold_first) else "400"
        fill = color if i == 0 else MUTED
        out.append(
            f'<text x="{x}" y="{y + i * 21}" text-anchor="middle" font-family="{FONT}" '
            f'font-size="{size}" font-weight="{weight}" fill="{fill}">{html.escape(line)}</text>'
        )
    return "".join(out)


def arrow(x1, y1, x2, y2, label=None, color=LINE, dashed=False, label_dy=-10):
    dash = ' stroke-dasharray="6 5"' if dashed else ""
    s = (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1.6"{dash} '
        f'marker-end="url(#arrow-{"deny" if color == DENY else "ink"})"/>'
    )
    if label:
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2 + label_dy
        anchor = "middle" if y1 == y2 else "start"
        dx = 0 if y1 == y2 else 8
        s += (
            f'<text x="{mx + dx}" y="{my}" text-anchor="{anchor}" font-family="{FONT}" font-size="15" '
            f'fill="{color}">{html.escape(label)}</text>'
        )
    return s


parts = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
    (
        "<title>How it works: the agent calls cart tools through AgentCore Gateway; AgentCore Policy "
        "allows or denies each call; the tool Lambda keeps the cart in DynamoDB and calls AgentCore Payments "
        "CreatePaymentIntent; the intent is CREATED.</title>"
    ),
    (
        "<defs>"
        f'<marker id="arrow-ink" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{LINE}"/></marker>'
        f'<marker id="arrow-deny" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{DENY}"/></marker>'
        "</defs>"
    ),
    f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
]

# AWS Cloud group around everything except the buyer, per the icon guidelines' group style.
parts.append(
    f'<rect x="215" y="40" width="{W - 230}" height="{H - 60}" rx="4" fill="none" '
    f'stroke="#232f3e" stroke-width="1.2"/>'
    f'<text x="227" y="60" font-family="{FONT}" font-size="15" font-weight="600" fill="#232f3e">'
    "AWS Cloud</text>"
)

half = ICON / 2 + 6
# Edges. The first label sits inside the AWS Cloud group, clear of its border.
parts.append(arrow(95 + half, Y1, 385 - half, Y1))
parts.append(
    f'<text x="281" y="{Y1 + 20}" text-anchor="middle" font-family="{FONT}" font-size="15" '
    f'fill="{LINE}">prompt + buyerId</text>'
)
parts.append(arrow(385 + half, Y1, 615 - half, Y1, "MCP tools/call, SigV4"))
parts.append(arrow(615 + half, Y1, 835 - half, Y1))
parts.append(arrow(835 + half, Y1, 1065 - half, Y1, "allow"))
parts.append(arrow(835, Y1 + half + 54, 835, Y2 - 22, "deny", color=DENY, label_dy=0))
parts.append(arrow(1065, Y1 + half + 54, 1065, Y2 - half, label_dy=0))
parts.append(arrow(1065 + half, Y1, 1295 - half, Y1, "CreatePaymentIntent"))
parts.append(arrow(1295 + half, Y1, 1455 - 40, Y1))

for uid, (x, y, kind, lines) in NODES.items():
    parts.append(icon_svg(kind, x, y, uid))
    parts.append(text_lines(x, y + ICON / 2 + 20, lines))
for uid, (x, y, lines, color) in TERMINALS.items():
    parts.append(text_lines(x, y + 4, lines, color=color))

parts.append(
    f'<text x="{W - 15}" y="{H - 8}" text-anchor="end" font-family="{FONT}" font-size="12" '
    f'fill="{MUTED}">Icons: AWS Architecture Icons</text>'
)
parts.append("</svg>")

OUT.mkdir(parents=True, exist_ok=True)
svg_path = OUT / "how-it-works.svg"
svg_path.write_text("\n".join(parts))

print("wrote", svg_path)

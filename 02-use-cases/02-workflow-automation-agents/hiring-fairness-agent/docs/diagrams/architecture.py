"""Hiring Fairness Agent — high-level architecture (AWS icons via mingrammer diagrams).

Source of truth for the app-root architecture.png. Regenerate with:
    uv run --with diagrams python3 docs/diagrams/architecture.py
(run from the hiring-fairness-agent/ directory)
"""

# The diagrams DSL builds edges with `a >> b` expressions whose results are not used.
# pylint: disable=expression-not-assigned,pointless-statement

import os

from diagrams import Cluster, Diagram, Edge
from diagrams.aws.compute import ECR, Lambda
from diagrams.aws.devtools import Codebuild
from diagrams.aws.general import Client, User
from diagrams.aws.management import Cloudwatch
from diagrams.aws.ml import Bedrock
from diagrams.custom import Custom
from diagrams.generic.storage import Storage

ICONS = os.path.join(os.path.dirname(__file__), "icons")
APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(APP_ROOT, "architecture")


def ac(label, icon):
    """Diagram node with an AgentCore icon from docs/diagrams/icons."""
    return Custom(label, os.path.join(ICONS, icon), **NODE)


NODE = {
    "width": "1.05",
    "height": "1.35",
    "fixedsize": "true",
    "imagescale": "true",
    "imagepos": "tc",
    "labelloc": "b",
    "shape": "box",
    "style": "rounded,filled",
    "fillcolor": "white",
    "color": "#cccccc",
    "penwidth": "1.0",
    "fontsize": "8",
    "margin": "0.06,0.04",
}

graph_attr = {
    "fontsize": "15",
    "labelloc": "t",
    "pad": "0.5",
    "splines": "spline",
    "bgcolor": "transparent",
    "nodesep": "0.30",
    "ranksep": "1.3",
    "size": "13.33,7.5",
    "dpi": "200",
}

edge = Edge(color="#555555")
dashed = Edge(color="#8e44ad", style="dashed")
dotted = Edge(color="#888888", style="dotted")

with Diagram(
    "Hiring Fairness Agent — Architecture",
    filename=OUT,
    show=False,
    direction="LR",
    outformat=["png"],
    graph_attr=graph_attr,
    node_attr={"fontname": "Helvetica"},
):
    with Cluster("Local audit workflow (scripts/)", graph_attr={"bgcolor": "#fff3e0"}):
        dataset = Storage("Bias in Bios\n(Hugging Face)", **NODE)
        prepare = Client("1. Prepare pools\n+ twins", **NODE)
        screen = Client("2. Screen\napplicants", **NODE)
        gate = Client("3. Fairness\ngate", **NODE)
        judge_cli = Client("4. Per-decision\njudge", **NODE)
        recruiter = User("Recruiter /\ntest_invoke", **NODE)

    with Cluster("Amazon Bedrock AgentCore", graph_attr={"bgcolor": "#e8f4fd"}):
        runtime = ac("Runtime\n(Strands agent)", "AgentCoreRuntime.png")
        clarify_ev = ac("Evaluator\nClarifyBiasChecks\n(code, SESSION)", "AgentCore.png")
        judge = ac("Evaluator\nFairnessJudge\n(LLM, TRACE)", "AgentCore.png")
        online = ac("Online Eval\n(judge + Stereotyping)", "AgentCore.png")
        bedrock = Bedrock("Bedrock\nClaude Sonnet 4.6\n(T=0)", **NODE)

    with Cluster("Deployed by CDK", graph_attr={"bgcolor": "#f0f9e8"}):
        build = Codebuild("CodeBuild\n(Runtime image)", **NODE)
        fn = Lambda("Clarify Lambda\n(container,\nsmclarify)", **NODE)
        ecr = ECR("ECR\n(images)", **NODE)

    with Cluster("Observability", graph_attr={"bgcolor": "#f3e5f5"}):
        cw = Cloudwatch("CloudWatch\n+ X-Ray (OTEL)", **NODE)

    # Audit flow
    dataset >> Edge(label="download", **edge.attrs) >> prepare
    prepare >> Edge(label="applicants.json", **edge.attrs) >> screen
    screen >> Edge(label="screen mode, SigV4", **edge.attrs) >> runtime
    screen >> Edge(label="screening_results.json", **edge.attrs) >> gate
    gate >> Edge(label="Evaluate (session)", **edge.attrs) >> clarify_ev
    judge_cli >> Edge(label="Evaluate (trace)", **dashed.attrs) >> judge
    recruiter >> Edge(label="agent mode", **edge.attrs) >> runtime

    # AgentCore interactions
    runtime >> Edge(label="inference", **edge.attrs) >> bedrock
    clarify_ev >> Edge(label="invoke", **edge.attrs) >> fn
    build >> dotted >> ecr
    ecr >> dotted >> fn
    ecr >> dotted >> runtime
    judge >> dashed >> bedrock
    runtime >> dotted >> cw
    cw >> Edge(label="sampled sessions", **dashed.attrs) >> online
    online >> dashed >> judge

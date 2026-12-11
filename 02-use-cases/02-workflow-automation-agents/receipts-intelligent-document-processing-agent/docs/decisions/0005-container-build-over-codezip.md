# ADR-0005: Container Build Over CodeZip

**Status:** Accepted
**Date:** 2026-06-24

## Context

An AgentCore Runtime can be built as a zipped code artifact (`CodeZip`) or as a `Container` image. The receipts agent is a multi-step pipeline (Textract OCR, a deterministic table parser, a dual-agent extraction, MCP tool calls) with a non-trivial dependency set (`strands-agents`, `bedrock-agentcore`, `aws-opentelemetry-distro`, `mcp`, `botocore[crt]`).

## Decision

Build the Runtime as a `Container` (`build: "Container"` in `agentcore.json`). (Carries the claims sample's ADR-0005.)

## Reasoning

A container handles a larger, multi-dependency pipeline cleanly and gives reproducible builds. The image is built in the cloud (CodeBuild + ECR, synthesized by the CDK) — no local container engine is needed to deploy. `agentcore dev` is the exception: it builds the same Dockerfile and runs it locally, so it needs Docker, Podman or Finch.

## Alternatives Considered

`CodeZip`: lighter for a tiny single-file agent, but awkward once the dependency set and the multi-step pipeline grow. Rejected for this workload.

## Consequences

A deploy includes a container build (the slowest stage, a few minutes). The build runs in the cloud, so `deploy.sh` needs no container engine. (`build: "ContainerLocal"` is the v1 option that builds the image on your machine instead.)

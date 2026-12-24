FROM node:22-slim

ARG CLAUDE_CODE_VERSION=2.1.304

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates python3 tini \
    && rm -rf /var/lib/apt/lists/*

# Claude Code in its own prefix, so the warmup hook pins exactly this tree.
RUN npm install --global --prefix /opt/claude-code --no-audit --no-fund \
      "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
    && /opt/claude-code/bin/claude --version \
    && ln -s /opt/claude-code/bin/claude /usr/local/bin/claude

# uid/gid 1000 matches the S3 Files access point's POSIX user.
RUN userdel -r node && useradd -m -d /home/agent -u 1000 agent

USER agent
# Skills live on the S3 Files mount, shared by every session of the Runtime.
# The link dangles until a session mounts /mnt/s3files; server.py creates the directory.
RUN mkdir -p /home/agent/.claude \
    && ln -s /mnt/s3files/skills /home/agent/.claude/skills \
    && git config --global user.name "AgentCore Bot" \
    && git config --global user.email "agentcore@example.com"

COPY --chown=agent:agent server.py /app/server.py

ENV CLAUDE_CODE_USE_BEDROCK=1 \
    DISABLE_AUTOUPDATER=1 \
    HOME=/home/agent
WORKDIR /home/agent
EXPOSE 8080
# tini reaps the processes Claude Code leaves behind.
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python3", "/app/server.py"]

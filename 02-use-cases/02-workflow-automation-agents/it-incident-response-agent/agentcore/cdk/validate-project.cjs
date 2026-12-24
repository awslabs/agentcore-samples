// Use the installed, project-pinned schema before any cloud writes.
const { AgentCoreProjectSpecSchema } = require('@aws/agentcore-cdk');
AgentCoreProjectSpecSchema.parse(require('../agentcore.json'));

# ClarifyBiasChecks evaluator Lambda. smclarify pulls in pandas, scipy and scikit-learn, which
# exceed the 250 MB zip limit, so CDK builds this directory as a container image
# (agentcore/cdk/lib/cdk-stack.ts) and registers it as an external code-based evaluator.
FROM public.ecr.aws/lambda/python:3.12
RUN pip install --no-cache-dir smclarify==0.5
COPY lambda_function.py ${LAMBDA_TASK_ROOT}/
CMD ["lambda_function.lambda_handler"]

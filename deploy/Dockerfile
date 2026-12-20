# Build from the repository root:  docker build --platform linux/amd64 --provenance=false --sbom=false -f deploy/Dockerfile .
FROM public.ecr.aws/lambda/python:3.12
RUN dnf install -y libgomp && dnf clean all
COPY requirements-lambda.txt ./
RUN pip install --no-cache-dir -r requirements-lambda.txt
# CatBoost's loader imports scipy even for inference-only prediction.
RUN pip install --no-cache-dir --no-deps catboost==1.2.10 scipy==1.18.1
COPY src/ ${LAMBDA_TASK_ROOT}/
COPY web/ ${LAMBDA_TASK_ROOT}/web/
COPY config.yaml ${LAMBDA_TASK_ROOT}/config.yaml
CMD ["handler.recommend_handler"]

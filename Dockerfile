FROM python:3.12-slim
WORKDIR /usr/local/lib/python3.12/site-packages/gnomon
COPY src/gnomon/__init__.py src/gnomon/mcp_server.py src/gnomon/reader.py ./
USER 65534:65534
ENTRYPOINT ["python","-IB","-m","gnomon.mcp_server","/reports/latest.json"]

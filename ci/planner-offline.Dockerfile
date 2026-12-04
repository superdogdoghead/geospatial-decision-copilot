FROM python:3.12-slim-bookworm

COPY requirements.txt requirements-polygon-audit.txt /tmp/
RUN python -m pip install --no-cache-dir --only-binary=:all: \
        -r /tmp/requirements.txt -r /tmp/requirements-polygon-audit.txt \
    && python -m pip check

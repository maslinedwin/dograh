FROM dograhai/dograh-api:1.53.0@sha256:ab1a83dc688bdcbc9115bef81a1e6d881b9eea09f67d1a5d6ebb56b40dcc5a3a
COPY --chown=dograh:dograh api/services/pipecat/realtime/openai_live.py /app/api/services/pipecat/realtime/openai_live.py

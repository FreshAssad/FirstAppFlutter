# n8n + token-opt in one image (self-hosted).
#
# Build:  docker build -t n8n-tokenopt -f docker/Dockerfile .
# Run:    docker run -it --rm -p 5678:5678 n8n-tokenopt
#
# The official n8n image is Alpine-based; python3/pipx come from apk.
FROM docker.n8n.io/n8nio/n8n:latest

USER root

# token-opt CLI (isolated via pipx so it never conflicts with n8n's runtime).
RUN apk add --no-cache python3 pipx \
    && pipx install token-opt \
    && ln -s /root/.local/bin/token-opt /usr/local/bin/token-opt

# Optional heavier backends — uncomment what you need:
# RUN pipx inject token-opt "token-opt[doc]"      # PDF/DOCX/PPTX/XLSX extraction
# RUN pipx inject token-opt "token-opt[code]"     # tree-sitter grammars for compress code
# RUN pipx inject token-opt "token-opt[pymupdf]"  # hi-fi PDF backend (AGPL-3.0!)

# The community node itself: install from npm once published, or copy the
# package in during development.
# RUN npm install -g n8n-nodes-token-opt
# ENV N8N_CUSTOM_EXTENSIONS="/usr/local/lib/node_modules/n8n-nodes-token-opt"

USER node

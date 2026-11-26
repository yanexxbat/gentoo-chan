#!/bin/bash
# System setup for gentoo-chan: Ollama with Vulkan backend (RTX 3060).
# Only touches /etc/portage/{package.accept_keywords,package.use,package.env}/gentoo-chan,
# /etc/portage/env/gentoo-chan-ollama-user.conf and installs sci-ml/ollama.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run as root (sudo)"; exit 1; }

install -d /etc/portage/package.accept_keywords /etc/portage/package.use
cat > /etc/portage/package.accept_keywords/gentoo-chan <<'K'
# gentoo-chan: local LLM backend
=sci-ml/ollama-0.40.17 ~amd64
=sci-ml/ggml-1.0.0 ~amd64
K
cat > /etc/portage/package.use/gentoo-chan <<'U'
# gentoo-chan: Vulkan GPU backend + Zen3 CPU flags for ggml
sci-ml/ggml vulkan openmp CPU_FLAGS_X86: avx avx2 bmi2 f16c fma3 sse4_2
U

# The ollama service user needs the video group to open /dev/nvidia* (Vulkan on NVIDIA).
# acct-user/ollama[cuda] would do this, but the flag is stable-masked in the profile.
install -d /etc/portage/env /etc/portage/package.env
cat > /etc/portage/env/gentoo-chan-ollama-user.conf <<'E'
# gentoo-chan: give the ollama service user GPU access
ACCT_USER_OLLAMA_GROUPS_ADD="video"
E
echo "acct-user/ollama gentoo-chan-ollama-user.conf" > /etc/portage/package.env/gentoo-chan

emerge --ask=n --noreplace --verbose sci-ml/ollama
emerge --ask=n --oneshot acct-user/ollama   # apply the group change if the user already existed
rc-service ollama start || rc-service ollama restart
sleep 2
curl -s localhost:11434/api/version && echo && echo "ollama OK"

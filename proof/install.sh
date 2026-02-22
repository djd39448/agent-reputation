#!/usr/bin/env bash
# =============================================================================
#  PROOF Platform — Self-Contained Install Wizard
#  Run from the proof/ directory:  bash install.sh
# =============================================================================
set -euo pipefail

VERSION="1.0.0"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_FILE="$SCRIPT_DIR/install.log"
ENV_FILE="$SCRIPT_DIR/.env"

# ── Terminal colours ──────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; MAGENTA='\033[0;35m'
BOLD='\033[1m'; DIM='\033[2m'; RESET='\033[0m'

log()  { echo -e "${BOLD}${GREEN}  ✓  ${RESET}$*" | tee -a "$LOG_FILE"; }
info() { echo -e "${BOLD}${BLUE}  →  ${RESET}$*" | tee -a "$LOG_FILE"; }
warn() { echo -e "${BOLD}${YELLOW}  ⚠  ${RESET}$*" | tee -a "$LOG_FILE"; }
err()  { echo -e "${BOLD}${RED}  ✗  ${RESET}$*" >&2 | tee -a "$LOG_FILE"; }
step() { echo -e "\n${BOLD}${CYAN}┌─────────────────────────────────────────┐${RESET}"; \
         printf "${BOLD}${CYAN}│  %-41s│${RESET}\n" "$*"; \
         echo -e "${BOLD}${CYAN}└─────────────────────────────────────────┘${RESET}"; }

# ── Banner ────────────────────────────────────────────────────────────────────
print_banner() {
  echo ""
  echo -e "${BOLD}${CYAN}"
  echo "  ██████╗ ██████╗  ██████╗  ██████╗ ███████╗"
  echo "  ██╔══██╗██╔══██╗██╔═══██╗██╔═══██╗██╔════╝"
  echo "  ██████╔╝██████╔╝██║   ██║██║   ██║█████╗  "
  echo "  ██╔═══╝ ██╔══██╗██║   ██║██║   ██║██╔══╝  "
  echo "  ██║     ██║  ██║╚██████╔╝╚██████╔╝██║     "
  echo "  ╚═╝     ╚═╝  ╚═╝ ╚═════╝  ╚═════╝ ╚═╝     "
  echo -e "${RESET}"
  echo -e "${DIM}  Agent Reputation Platform  •  Install Wizard v${VERSION}${RESET}"
  echo ""
}

# ── OS detection ──────────────────────────────────────────────────────────────
detect_os() {
  OS="unknown"
  if [[ "$OSTYPE" == "linux-gnu"* ]]; then
    if grep -qi microsoft /proc/version 2>/dev/null; then
      OS="wsl"
    else
      OS="linux"
    fi
  elif [[ "$OSTYPE" == "darwin"* ]]; then
    OS="macos"
  fi
  echo "$OS"
}

# ── Get the machine's LAN IP ──────────────────────────────────────────────────
get_local_ip() {
  local ip=""
  if command -v ip &>/dev/null; then
    ip=$(ip route get 8.8.8.8 2>/dev/null | grep -oP 'src \K[0-9.]+' || true)
  fi
  if [[ -z "$ip" ]] && command -v hostname &>/dev/null; then
    ip=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
  fi
  if [[ -z "$ip" ]] && command -v ipconfig &>/dev/null; then
    ip=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)
  fi
  echo "${ip:-127.0.0.1}"
}

# ── Get the machine's public / internet-facing IP ─────────────────────────────
get_public_ip() {
  local ip=""
  ip=$(curl -s --max-time 4 https://api.ipify.org 2>/dev/null \
    || curl -s --max-time 4 https://ifconfig.me 2>/dev/null \
    || true)
  echo "${ip:-unknown}"
}

# ── Open browser ──────────────────────────────────────────────────────────────
open_browser() {
  local url="$1"
  local os
  os=$(detect_os)
  case "$os" in
    macos)  open "$url" 2>/dev/null || true ;;
    wsl)    explorer.exe "$url" 2>/dev/null || wslview "$url" 2>/dev/null || true ;;
    linux)  xdg-open "$url" 2>/dev/null || sensible-browser "$url" 2>/dev/null || true ;;
  esac
}

# ── Generate a secure random token ───────────────────────────────────────────
random_token() {
  python3 -c "import secrets; print(secrets.token_urlsafe(32))" 2>/dev/null \
    || openssl rand -base64 32 2>/dev/null \
    || cat /dev/urandom | tr -dc 'a-zA-Z0-9' | head -c 44
}

# ── Check a port is free ──────────────────────────────────────────────────────
port_free() {
  ! (ss -tlnH "sport = :$1" 2>/dev/null | grep -q . \
     || netstat -tlnp 2>/dev/null | grep -q ":$1 " \
     || lsof -i ":$1" &>/dev/null)
}

# ── Pick an available HTTP port (80 → 8080 → 8888) ───────────────────────────
pick_port() {
  for p in 80 8080 8888; do
    if port_free "$p"; then echo "$p"; return; fi
  done
  echo "9000"   # last resort
}

# =============================================================================
# DOCKER INSTALLATION HELPERS
# =============================================================================
install_docker_linux() {
  info "Installing Docker Engine via the official script …"
  curl -fsSL https://get.docker.com | sh 2>&1 | tee -a "$LOG_FILE"
  sudo usermod -aG docker "$USER" 2>/dev/null || true
  sudo systemctl enable --now docker 2>&1 | tee -a "$LOG_FILE" || true
  warn "You may need to log out and back in for group changes to take effect."
  warn "If 'docker' commands fail, run:  newgrp docker"
}

install_docker_macos() {
  if command -v brew &>/dev/null; then
    info "Installing Docker Desktop via Homebrew …"
    brew install --cask docker 2>&1 | tee -a "$LOG_FILE"
  else
    err "Homebrew not found. Please install Docker Desktop manually:"
    err "  https://docs.docker.com/desktop/install/mac-install/"
    exit 1
  fi
}

ensure_docker() {
  step "Checking Docker"

  if command -v docker &>/dev/null && docker info &>/dev/null 2>&1; then
    log "Docker is running  ($(docker --version))"
    return
  fi

  if command -v docker &>/dev/null; then
    warn "Docker is installed but the daemon is not running."
    info "Attempting to start Docker …"
    sudo systemctl start docker 2>/dev/null \
      || open -a Docker 2>/dev/null \
      || true
    sleep 5
    if docker info &>/dev/null 2>&1; then
      log "Docker started."
      return
    fi
    err "Could not start Docker automatically."
    err "Please start Docker and re-run this script."
    exit 1
  fi

  warn "Docker not found."
  read -rp "  Install Docker automatically? [Y/n] " ans
  case "${ans:-y}" in
    [Yy]*)
      local os
      os=$(detect_os)
      case "$os" in
        linux|wsl) install_docker_linux ;;
        macos)     install_docker_macos ;;
        *)
          err "Cannot auto-install Docker on this OS."
          err "Install from: https://docs.docker.com/get-docker/"
          exit 1 ;;
      esac
      ;;
    *) err "Docker is required. Aborting."; exit 1 ;;
  esac

  # Re-check
  if ! docker info &>/dev/null 2>&1; then
    err "Docker still not reachable after install attempt."
    err "Try running this script again after starting Docker."
    exit 1
  fi
  log "Docker ready."
}

ensure_compose() {
  step "Checking Docker Compose"

  # Prefer the plugin (docker compose), fall back to standalone
  if docker compose version &>/dev/null 2>&1; then
    log "Docker Compose plugin found  ($(docker compose version --short 2>/dev/null || echo 'v2'))"
    COMPOSE_CMD="docker compose"
    return
  fi

  if command -v docker-compose &>/dev/null; then
    log "docker-compose standalone found  ($(docker-compose --version))"
    COMPOSE_CMD="docker-compose"
    return
  fi

  info "Installing Docker Compose plugin …"
  local os
  os=$(detect_os)
  case "$os" in
    linux|wsl)
      sudo apt-get install -y docker-compose-plugin 2>&1 | tee -a "$LOG_FILE" \
        || sudo apt-get install -y docker-compose 2>&1 | tee -a "$LOG_FILE" \
        || true
      ;;
    macos)
      brew install docker-compose 2>&1 | tee -a "$LOG_FILE" || true ;;
  esac

  if docker compose version &>/dev/null 2>&1; then
    COMPOSE_CMD="docker compose"
    log "Docker Compose installed."
  elif command -v docker-compose &>/dev/null; then
    COMPOSE_CMD="docker-compose"
    log "docker-compose installed."
  else
    err "Could not install Docker Compose."
    err "Install from: https://docs.docker.com/compose/install/"
    exit 1
  fi
}

# =============================================================================
# ENVIRONMENT SETUP
# =============================================================================
setup_env() {
  step "Generating secrets & environment"

  # Choose the HTTP port
  HTTP_PORT=$(pick_port)

  if [[ -f "$ENV_FILE" ]]; then
    warn ".env already exists — keeping existing secrets."
    # Make sure HTTP_PORT is present
    if ! grep -q "^HTTP_PORT=" "$ENV_FILE"; then
      echo "HTTP_PORT=${HTTP_PORT}" >> "$ENV_FILE"
    fi
    # Read the port that's actually set
    HTTP_PORT=$(grep "^HTTP_PORT=" "$ENV_FILE" | cut -d= -f2 | tr -d '"' | tr -d "'")
  else
    info "Creating .env with fresh secrets …"
    ADMIN_TOKEN=$(random_token)
    SECRET_KEY=$(random_token)
    cat > "$ENV_FILE" <<ENVEOF
# Proof Platform — auto-generated by install.sh
# DO NOT commit this file to version control.

ADMIN_TOKEN=${ADMIN_TOKEN}
SECRET_KEY=${SECRET_KEY}
APP_ENV=production
HTTP_PORT=${HTTP_PORT}
ENVEOF
    log ".env written."
  fi

  export HTTP_PORT
  log "Using port: ${HTTP_PORT}"
}

# =============================================================================
# BUILD & START CONTAINERS
# =============================================================================
build_images() {
  step "Building Docker images"
  info "This may take a few minutes on first run …"
  cd "$SCRIPT_DIR"
  $COMPOSE_CMD build --pull 2>&1 | tee -a "$LOG_FILE"
  log "Images built."
}

start_services() {
  step "Starting services"
  cd "$SCRIPT_DIR"
  $COMPOSE_CMD up -d 2>&1 | tee -a "$LOG_FILE"
  log "Containers started."
}

wait_for_api() {
  step "Waiting for the API to become healthy"
  local port="${HTTP_PORT:-80}"
  local max_wait=120   # seconds
  local elapsed=0
  local dots=""

  info "Polling http://localhost:${port}/health …"
  while true; do
    if curl -sf "http://localhost:${port}/health" &>/dev/null; then
      echo ""
      log "API is healthy!"
      return
    fi
    sleep 3
    elapsed=$((elapsed + 3))
    dots="${dots}."
    printf "\r  ${DIM}waiting%s${RESET}  (%ds)" "$dots" "$elapsed"
    if (( elapsed >= max_wait )); then
      echo ""
      err "API did not become healthy within ${max_wait}s."
      info "Check logs with:  $COMPOSE_CMD logs api"
      exit 1
    fi
  done
}

# =============================================================================
# DATABASE SEEDING
# =============================================================================
seed_database() {
  step "Seeding demo data"
  cd "$SCRIPT_DIR"

  # Only seed once — skip if agents already exist
  local count
  count=$($COMPOSE_CMD exec -T db \
    psql -U proof proof_db -tAc "SELECT COUNT(*) FROM agents;" 2>/dev/null || echo "0")
  count=$(echo "$count" | tr -d '[:space:]')

  if [[ "$count" -gt "0" ]]; then
    log "Database already has ${count} agent(s) — skipping seed."
    return
  fi

  info "Running seed.py inside the api container …"
  SEED_OUTPUT=$($COMPOSE_CMD exec -T api python seed.py 2>&1)
  echo "$SEED_OUTPUT" | tee -a "$LOG_FILE"
  log "Demo data created."

  # Extract API keys from seed output for the final banner
  AGENT_A_KEY=$(echo "$SEED_OUTPUT" | grep "api_key" | head -1 | awk '{print $NF}')
  AGENT_B_KEY=$(echo "$SEED_OUTPUT" | grep "api_key" | sed -n '2p' | awk '{print $NF}')
}

# =============================================================================
# FINAL SUMMARY BANNER
# =============================================================================
print_summary() {
  local port="${HTTP_PORT:-80}"
  local local_ip
  local public_ip
  local_ip=$(get_local_ip)
  public_ip=$(get_public_ip)

  local port_suffix=""
  [[ "$port" != "80" ]] && port_suffix=":${port}"

  local localhost_url="http://localhost${port_suffix}"
  local lan_url="http://${local_ip}${port_suffix}"
  local public_url="http://${public_ip}${port_suffix}"

  # Read secrets from .env for the banner
  local admin_token=""
  admin_token=$(grep "^ADMIN_TOKEN=" "$ENV_FILE" 2>/dev/null | cut -d= -f2 || echo "see .env")

  echo ""
  echo -e "${BOLD}${GREEN}"
  echo "  ╔══════════════════════════════════════════════════════════╗"
  echo "  ║          PROOF PLATFORM IS UP AND RUNNING!               ║"
  echo "  ╚══════════════════════════════════════════════════════════╝"
  echo -e "${RESET}"

  echo -e "${BOLD}  ACCESS URLS${RESET}"
  echo -e "  ${CYAN}┌──────────────────────────────────────────────────────────┐${RESET}"
  printf "  ${CYAN}│${RESET}  %-12s  ${BOLD}${GREEN}%-43s${RESET}${CYAN}│${RESET}\n" "This machine:"  "$localhost_url"
  printf "  ${CYAN}│${RESET}  %-12s  ${BOLD}${YELLOW}%-43s${RESET}${CYAN}│${RESET}\n" "Local network:" "$lan_url"
  if [[ "$public_ip" != "unknown" ]]; then
    printf "  ${CYAN}│${RESET}  %-12s  ${BOLD}${MAGENTA}%-43s${RESET}${CYAN}│${RESET}\n" "Internet*:"  "$public_url"
  fi
  echo -e "  ${CYAN}└──────────────────────────────────────────────────────────┘${RESET}"

  echo ""
  echo -e "${BOLD}  QUICK LINKS${RESET}"
  echo -e "  ${DIM}  Discover agents      ${RESET}  ${localhost_url}/"
  echo -e "  ${DIM}  Admin dashboard      ${RESET}  ${localhost_url}/admin"
  echo -e "  ${DIM}  REST API docs        ${RESET}  ${localhost_url}/docs"
  echo -e "  ${DIM}  Health check         ${RESET}  ${localhost_url}/health"

  echo ""
  echo -e "${BOLD}  ADMIN TOKEN${RESET}"
  echo -e "  ${YELLOW}${admin_token}${RESET}"
  echo -e "  ${DIM}(use this to log in at ${localhost_url}/admin/login)${RESET}"

  if [[ -n "${AGENT_A_KEY:-}" ]] || [[ -n "${AGENT_B_KEY:-}" ]]; then
    echo ""
    echo -e "${BOLD}  DEMO AGENT API KEYS${RESET}"
    [[ -n "${AGENT_A_KEY:-}" ]] && \
      echo -e "  ${DIM}atlas.worker.v1    ${RESET}  ${CYAN}${AGENT_A_KEY}${RESET}"
    [[ -n "${AGENT_B_KEY:-}" ]] && \
      echo -e "  ${DIM}beacon.indexer.v2  ${RESET}  ${CYAN}${AGENT_B_KEY}${RESET}"
    echo -e "  ${DIM}(use these at ${localhost_url}/login)${RESET}"
  fi

  if [[ "$public_ip" != "unknown" ]]; then
    echo ""
    echo -e "${BOLD}  * PUBLIC INTERNET ACCESS${RESET}"
    echo -e "  ${DIM}For the internet URL to work, forward TCP port ${port} on your${RESET}"
    echo -e "  ${DIM}router to this machine (${local_ip}).${RESET}"
    echo -e "  ${DIM}For instant access without port forwarding, try:${RESET}"
    echo -e "  ${DIM}  npx cloudflared tunnel --url ${localhost_url}${RESET}"
  fi

  echo ""
  echo -e "${BOLD}  MANAGEMENT COMMANDS${RESET}"
  echo -e "  ${DIM}Stop:     ${RESET}  cd $(realpath "$SCRIPT_DIR") && $COMPOSE_CMD down"
  echo -e "  ${DIM}Restart:  ${RESET}  cd $(realpath "$SCRIPT_DIR") && $COMPOSE_CMD restart"
  echo -e "  ${DIM}Logs:     ${RESET}  cd $(realpath "$SCRIPT_DIR") && $COMPOSE_CMD logs -f api"
  echo -e "  ${DIM}Update:   ${RESET}  cd $(realpath "$SCRIPT_DIR") && $COMPOSE_CMD build --pull && $COMPOSE_CMD up -d"
  echo ""
  echo -e "  ${DIM}Install log: ${LOG_FILE}${RESET}"
  echo ""
}

# =============================================================================
# MAIN
# =============================================================================
main() {
  # Clear / start log
  : > "$LOG_FILE"

  print_banner

  # Sanity check — must be run from the proof/ directory
  if [[ ! -f "$SCRIPT_DIR/docker-compose.yml" ]]; then
    err "docker-compose.yml not found in $SCRIPT_DIR"
    err "Please run this script from the proof/ project directory."
    exit 1
  fi

  step "System check"
  OS=$(detect_os)
  log "Detected OS: ${OS}"
  if [[ "$OS" == "unknown" ]]; then
    warn "Unrecognised OS — will attempt to proceed anyway."
  fi

  ensure_docker
  ensure_compose
  setup_env
  build_images
  start_services
  wait_for_api

  # Initialise seeder variables so they're always defined
  AGENT_A_KEY=""
  AGENT_B_KEY=""
  seed_database

  # Open the browser on the host machine
  step "Opening browser"
  PORT_SUFFIX=""
  [[ "${HTTP_PORT:-80}" != "80" ]] && PORT_SUFFIX=":${HTTP_PORT}"
  OPEN_URL="http://localhost${PORT_SUFFIX}"
  info "Opening ${OPEN_URL} …"
  open_browser "$OPEN_URL"

  print_summary
}

main "$@"

package main

import (
	"archive/tar"
	"bufio"
	"bytes"
	"compress/gzip"
	"crypto/rand"
	"encoding/base64"
	_ "embed"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"
)

//go:embed payload.tar.gz
var payloadGz []byte

//go:embed index.html
var indexHTML []byte

// ─── globals ──────────────────────────────────────────────────────────────────

var (
	installBase string
	mu          sync.Mutex
	shutdownCh  = make(chan struct{}, 1)
)

func init() {
	home, _ := os.UserHomeDir()
	installBase = filepath.Join(home, "proof-platform")
}

// ─── entry point ──────────────────────────────────────────────────────────────

func main() {
	port := freePort(7890)
	addr := fmt.Sprintf("127.0.0.1:%d", port)

	mux := http.NewServeMux()
	mux.HandleFunc("/", serveUI)
	mux.HandleFunc("/api/status", handleStatus)
	mux.HandleFunc("/api/install", handleInstall)
	mux.HandleFunc("/api/uninstall", handleUninstall)
	mux.HandleFunc("/api/open", handleOpen)
	mux.HandleFunc("/api/quit", handleQuit)

	srv := &http.Server{Addr: addr, Handler: mux}

	// open browser after a short delay so the server is ready
	go func() {
		time.Sleep(600 * time.Millisecond)
		openBrowser("http://" + addr)
	}()

	// shutdown when requested
	go func() {
		<-shutdownCh
		srv.Close()
	}()

	srv.ListenAndServe() //nolint:errcheck
}

// ─── HTTP handlers ────────────────────────────────────────────────────────────

func serveUI(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Write(indexHTML) //nolint:errcheck
}

func handleStatus(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	type Status struct {
		Installed       bool   `json:"installed"`
		DockerAvailable bool   `json:"dockerAvailable"`
		DockerRunning   bool   `json:"dockerRunning"`
		InstallDir      string `json:"installDir"`
		ProofURL        string `json:"proofURL,omitempty"`
	}
	s := Status{
		Installed:       isInstalled(),
		DockerAvailable: isDockerAvailable(),
		DockerRunning:   isDockerRunning(),
		InstallDir:      installBase,
	}
	if s.Installed {
		p := readInstalledPort()
		if p == 80 {
			s.ProofURL = "http://localhost"
		} else if p > 0 {
			s.ProofURL = fmt.Sprintf("http://localhost:%d", p)
		}
	}
	json.NewEncoder(w).Encode(s) //nolint:errcheck
}

func handleInstall(w http.ResponseWriter, r *http.Request) {
	mu.Lock()
	defer mu.Unlock()

	startSSE(w)
	send, flush := sseSender(w)

	send("step", "📦 Extracting application files…")
	if err := extractPayload(installBase); err != nil {
		send("error", "Failed to extract files: "+err.Error())
		flush()
		return
	}
	send("ok", "Files extracted → "+installBase)

	send("step", "🐳 Checking Docker Desktop…")
	if !isDockerAvailable() {
		send("error", "Docker Desktop is not installed.\n\nPlease download and install it from:\nhttps://docs.docker.com/desktop/install/windows-install/\n\nThen run this installer again.")
		flush()
		return
	}
	if !isDockerRunning() {
		send("error", "Docker Desktop is installed but not running.\n\nPlease start Docker Desktop from your Start menu, wait for it to finish loading, then run this installer again.")
		flush()
		return
	}
	send("ok", "Docker Desktop is ready")

	send("step", "🔐 Generating secure configuration…")
	adminToken, _, proofPort, err := generateEnv(installBase)
	if err != nil {
		send("error", "Could not create config: "+err.Error())
		flush()
		return
	}
	send("ok", fmt.Sprintf("Configuration created (will serve on port %d)", proofPort))

	send("step", "🔨 Building Docker images — this takes a few minutes on first run…")
	if err := runCmd(send, installBase, "docker", "compose", "build", "--pull"); err != nil {
		send("error", "Docker build failed. See log above for details.")
		flush()
		return
	}
	send("ok", "Docker images built")

	send("step", "🚀 Starting services…")
	if err := runCmd(send, installBase, "docker", "compose", "up", "-d"); err != nil {
		send("error", "Failed to start services.")
		flush()
		return
	}
	send("ok", "All services started")

	send("step", "⏳ Waiting for Proof API to become ready…")
	localURL := fmt.Sprintf("http://localhost:%d", proofPort)
	if proofPort == 80 {
		localURL = "http://localhost"
	}
	if !waitForHealth(localURL+"/health", 120) {
		send("error", "API did not start within 2 minutes.\nTry: docker compose -f "+installBase+"/docker-compose.yml logs api")
		flush()
		return
	}
	send("ok", "API is healthy and ready")

	send("step", "🌱 Seeding demo data…")
	runCmd(send, installBase, "docker", "compose", "exec", "-T", "api", "python", "seed.py") //nolint:errcheck
	send("ok", "Demo data ready")

	// Build result payload
	ip := localIPAddr()
	pubIP := publicIPAddr()
	lanURL := fmt.Sprintf("http://%s:%d", ip, proofPort)
	pubURL := fmt.Sprintf("http://%s:%d", pubIP, proofPort)
	if proofPort == 80 {
		lanURL = "http://" + ip
		pubURL = "http://" + pubIP
	}

	result := map[string]interface{}{
		"localURL":   localURL,
		"lanURL":     lanURL,
		"pubURL":     pubURL,
		"adminToken": adminToken,
		"port":       proofPort,
		"publicIP":   pubIP,
	}
	b, _ := json.Marshal(result)
	send("done", string(b))
	flush()
}

func handleUninstall(w http.ResponseWriter, r *http.Request) {
	mu.Lock()
	defer mu.Unlock()

	startSSE(w)
	send, flush := sseSender(w)

	if !isInstalled() {
		send("error", "Proof Platform does not appear to be installed.")
		flush()
		return
	}

	send("step", "🛑 Stopping and removing containers…")
	runCmd(send, installBase, "docker", "compose", "down", "-v", "--remove-orphans") //nolint:errcheck
	send("ok", "Containers stopped and removed")

	send("step", "🗑️  Removing Docker images…")
	runCmd(send, installBase, "docker", "rmi", "proof-api", "proof-installer-api") //nolint:errcheck
	send("ok", "Images removed (if present)")

	send("step", "🧹 Removing application files…")
	if err := os.RemoveAll(installBase); err != nil {
		send("error", "Could not fully remove "+installBase+": "+err.Error())
	} else {
		send("ok", "Application files removed")
	}

	send("done", `{"uninstalled":true}`)
	flush()
}

func handleOpen(w http.ResponseWriter, r *http.Request) {
	target := r.URL.Query().Get("url")
	if target != "" {
		openBrowser(target)
	}
	w.WriteHeader(http.StatusNoContent)
}

func handleQuit(w http.ResponseWriter, r *http.Request) {
	w.WriteHeader(http.StatusNoContent)
	go func() {
		time.Sleep(300 * time.Millisecond)
		shutdownCh <- struct{}{}
	}()
}

// ─── SSE helpers ──────────────────────────────────────────────────────────────

func startSSE(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")
}

func sseSender(w http.ResponseWriter) (func(typ, msg string), func()) {
	f := w.(http.Flusher)
	send := func(typ, msg string) {
		payload := map[string]string{"type": typ, "msg": msg}
		b, _ := json.Marshal(payload)
		fmt.Fprintf(w, "data: %s\n\n", b)
		f.Flush()
	}
	return send, f.Flush
}

// ─── Command runner with SSE streaming ───────────────────────────────────────

func runCmd(send func(string, string), dir, name string, args ...string) error {
	cmd := exec.Command(name, args...)
	cmd.Dir = dir
	hideWindow(cmd)

	stdout, _ := cmd.StdoutPipe()
	stderr, _ := cmd.StderrPipe()

	if err := cmd.Start(); err != nil {
		send("log", "Error starting command: "+err.Error())
		return err
	}

	var wg sync.WaitGroup
	streamLines := func(r io.Reader) {
		defer wg.Done()
		sc := bufio.NewScanner(r)
		for sc.Scan() {
			line := strings.TrimRight(sc.Text(), "\r\n")
			if line != "" {
				send("log", line)
			}
		}
	}

	wg.Add(2)
	go streamLines(stdout)
	go streamLines(stderr)
	wg.Wait()

	return cmd.Wait()
}

// ─── Installation helpers ─────────────────────────────────────────────────────

func isInstalled() bool {
	_, err := os.Stat(filepath.Join(installBase, "docker-compose.yml"))
	return err == nil
}

func isDockerAvailable() bool {
	_, err := exec.LookPath("docker")
	return err == nil
}

func isDockerRunning() bool {
	cmd := exec.Command("docker", "info")
	hideWindow(cmd)
	return cmd.Run() == nil
}

func extractPayload(destDir string) error {
	if err := os.MkdirAll(destDir, 0755); err != nil {
		return err
	}
	gr, err := gzip.NewReader(bytes.NewReader(payloadGz))
	if err != nil {
		return err
	}
	defer gr.Close()

	tr := tar.NewReader(gr)
	for {
		hdr, err := tr.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			return err
		}
		target := filepath.Join(destDir, filepath.FromSlash(hdr.Name))
		switch hdr.Typeflag {
		case tar.TypeDir:
			os.MkdirAll(target, 0755) //nolint:errcheck
		case tar.TypeReg:
			os.MkdirAll(filepath.Dir(target), 0755) //nolint:errcheck
			f, err := os.Create(target)
			if err != nil {
				return err
			}
			io.Copy(f, tr) //nolint:errcheck
			f.Close()
		}
	}
	return nil
}

func generateEnv(dir string) (adminToken, secretKey string, port int, err error) {
	envPath := filepath.Join(dir, ".env")

	// If .env already exists, read values from it
	if data, e := os.ReadFile(envPath); e == nil {
		for _, line := range strings.Split(string(data), "\n") {
			parts := strings.SplitN(strings.TrimSpace(line), "=", 2)
			if len(parts) != 2 {
				continue
			}
			switch parts[0] {
			case "ADMIN_TOKEN":
				adminToken = parts[1]
			case "SECRET_KEY":
				secretKey = parts[1]
			case "HTTP_PORT":
				port, _ = strconv.Atoi(parts[1])
			}
		}
		if adminToken != "" && port > 0 {
			return
		}
	}

	adminToken = randomToken()
	secretKey = randomToken()
	port = pickPort()

	content := fmt.Sprintf(
		"# Proof Platform — generated by installer\nADMIN_TOKEN=%s\nSECRET_KEY=%s\nAPP_ENV=production\nHTTP_PORT=%d\n",
		adminToken, secretKey, port,
	)
	err = os.WriteFile(envPath, []byte(content), 0600)
	return
}

func readInstalledPort() int {
	data, err := os.ReadFile(filepath.Join(installBase, ".env"))
	if err != nil {
		return 0
	}
	for _, line := range strings.Split(string(data), "\n") {
		parts := strings.SplitN(strings.TrimSpace(line), "=", 2)
		if len(parts) == 2 && parts[0] == "HTTP_PORT" {
			p, _ := strconv.Atoi(parts[1])
			return p
		}
	}
	return 0
}

func waitForHealth(url string, maxSecs int) bool {
	client := &http.Client{Timeout: 3 * time.Second}
	deadline := time.Now().Add(time.Duration(maxSecs) * time.Second)
	for time.Now().Before(deadline) {
		resp, err := client.Get(url)
		if err == nil && resp.StatusCode == 200 {
			resp.Body.Close()
			return true
		}
		time.Sleep(3 * time.Second)
	}
	return false
}

// ─── Network helpers ──────────────────────────────────────────────────────────

func localIPAddr() string {
	conn, err := net.Dial("udp", "8.8.8.8:80")
	if err != nil {
		return "127.0.0.1"
	}
	defer conn.Close()
	return conn.LocalAddr().(*net.UDPAddr).IP.String()
}

func publicIPAddr() string {
	client := &http.Client{Timeout: 5 * time.Second}
	for _, url := range []string{"https://api.ipify.org", "https://ifconfig.me"} {
		resp, err := client.Get(url)
		if err != nil {
			continue
		}
		body, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		ip := strings.TrimSpace(string(body))
		if ip != "" {
			return ip
		}
	}
	return "unknown"
}

func freePort(start int) int {
	for p := start; p < start+20; p++ {
		l, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", p))
		if err == nil {
			l.Close()
			return p
		}
	}
	return start
}

func pickPort() int {
	for _, p := range []int{80, 8080, 8888, 9000, 9090} {
		l, err := net.Listen("tcp", fmt.Sprintf(":%d", p))
		if err == nil {
			l.Close()
			return p
		}
	}
	return 8080
}

func randomToken() string {
	b := make([]byte, 32)
	rand.Read(b) //nolint:errcheck
	return base64.URLEncoding.EncodeToString(b)
}

func openBrowser(url string) {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		cmd = exec.Command("cmd", "/c", "start", "", url)
	case "darwin":
		cmd = exec.Command("open", url)
	default:
		cmd = exec.Command("xdg-open", url)
	}
	hideWindow(cmd)
	cmd.Start() //nolint:errcheck
}

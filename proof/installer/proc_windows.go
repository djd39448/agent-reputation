//go:build windows

package main

import (
	"os/exec"
	"syscall"
)

// hideWindow prevents a console window from flashing when running
// subprocesses (docker, etc.) from a windowsgui binary.
func hideWindow(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
}

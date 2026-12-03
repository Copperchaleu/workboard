import { spawn } from "node:child_process";
import { constants } from "node:os";
import { fileURLToPath } from "node:url";

const windows = process.platform === "win32";
const project = fileURLToPath(new URL("../", import.meta.url));
const command = windows ? "powershell.exe" : "/bin/sh";
const launchArgs = windows
  ? ["-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "scripts/start-windows.ps1"]
  : ["启动工作台.sh"];
const child = spawn(command, [...launchArgs, ...process.argv.slice(2)], {
  cwd: project,
  stdio: "inherit",
  detached: !windows,
});

child.once("error", (error) => {
  console.error(error.message);
  process.exitCode = 1;
});
child.once("exit", (code, signal) => {
  process.exitCode = code ?? 128 + (constants.signals[signal] ?? 1);
});
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
    if (windows) {
      // Ctrl+C is delivered to the shared Windows console, including Python.
      if (signal !== "SIGINT") child.kill(signal);
    } else {
      try {
        process.kill(-child.pid, signal);
      } catch (error) {
        if (error.code !== "ESRCH") throw error;
      }
    }
  });
}

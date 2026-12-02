import { spawn } from "node:child_process";

const windows = process.platform === "win32";
const interpreters = windows ? [["py", "-3"], ["python"]] : [["python3"]];
const args = ["start.py", ...process.argv.slice(2)];
let child;

function launch(index) {
  const [command, ...options] = interpreters[index];
  const current = spawn(command, [...options, ...args], {
    stdio: "inherit",
    // The launcher forwards terminal signals to the backend on POSIX.
    detached: !windows,
  });
  child = current;
  current.once("error", (error) => {
    if (error.code === "ENOENT" && index + 1 < interpreters.length) {
      launch(index + 1);
      return;
    }
    console.error(error.message);
    process.exitCode = 1;
  });
  current.once("exit", (status) => {
    if (child === current) process.exitCode = status ?? 1;
  });
}

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => child?.kill(signal));
}
launch(0);

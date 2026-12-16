// Loaded only in Pi sessions started by AgentReview. No global plugin install.
import { unlinkSync } from "node:fs";
import { createServer, type Server } from "node:net";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  let server: Server | undefined;
  pi.on("session_start", async (_, ctx) => {
    const dir = process.env.AR_SOCKET_DIR;
    const id = ctx.sessionManager.getSessionId().replaceAll("-", "");
    if (!dir || !/^[a-f0-9]{32}$/.test(id)) return;
    const endpoint = createServer(socket => {
      socket.setTimeout(3000, () => socket.destroy());
      socket.on("error", () => socket.destroy());
      let data = "";
      socket.setEncoding("utf8");
      socket.on("data", chunk => {
        data += chunk;
        if (data.length > 65536 || server !== endpoint) return socket.destroy();
        if (!data.includes("\n")) return;
        socket.removeAllListeners("data");
        try {
          const {message} = JSON.parse(data);
          if (!message.startsWith("[AgentReview")) return socket.destroy();
          pi.sendUserMessage(message, {deliverAs:"followUp"});
          socket.end("ok\n");
        } catch { socket.destroy(); }
      });
    });
    server?.close();
    server = endpoint;
    const sockPath = join(dir, "pi-" + id + ".sock");
    try {
      unlinkSync(sockPath);
    } catch {
      /* ignore missing stale socket */
    }
    endpoint.on("error", () => ctx.ui.notify("AgentReview 接收端不可用", "warning"));
    endpoint.listen(sockPath);
  });
  pi.on("session_shutdown", async () => {
    server?.close();
    server = undefined;
  });
}

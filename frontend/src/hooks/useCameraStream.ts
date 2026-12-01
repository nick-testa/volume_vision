import { useEffect, useRef, useState } from "react";
import { wsUrl } from "../api";
import type { CameraStatus, FrameMessage } from "../types";

export type Connection = "connecting" | "open" | "closed";

/** Subscribes to /ws/stream and reconnects automatically. */
export function useCameraStream() {
  const [connection, setConnection] = useState<Connection>("connecting");
  const [frame, setFrame] = useState<FrameMessage | null>(null);
  const [status, setStatus] = useState<CameraStatus | null>(null);
  const [clientFps, setClientFps] = useState(0);
  const frameTimes = useRef<number[]>([]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: number | undefined;
    let disposed = false;

    const connect = () => {
      setConnection("connecting");
      ws = new WebSocket(wsUrl("/ws/stream"));
      ws.onopen = () => setConnection("open");
      ws.onclose = () => {
        setConnection("closed");
        if (!disposed) retry = window.setTimeout(connect, 1500);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "frame") {
          setFrame(msg as FrameMessage);
          const now = performance.now();
          const times = frameTimes.current;
          times.push(now);
          while (times.length && now - times[0] > 2000) times.shift();
          setClientFps(times.length > 1 ? ((times.length - 1) * 1000) / (now - times[0]) : 0);
        } else if (msg.type === "status") {
          const { type: _t, ...rest } = msg;
          setStatus(rest as CameraStatus);
        }
      };
    };
    connect();

    return () => {
      disposed = true;
      window.clearTimeout(retry);
      ws?.close();
    };
  }, []);

  return { connection, frame, status, clientFps };
}

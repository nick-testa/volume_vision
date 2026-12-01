import { createContext, useContext, type ReactNode } from "react";
import { useCameraStream } from "../hooks/useCameraStream";

type Stream = ReturnType<typeof useCameraStream>;

const StreamContext = createContext<Stream | null>(null);

/** One WebSocket for the whole app, so switching pages doesn't reconnect. */
export function StreamProvider({ children }: { children: ReactNode }) {
  const stream = useCameraStream();
  return <StreamContext.Provider value={stream}>{children}</StreamContext.Provider>;
}

export function useStream(): Stream {
  const ctx = useContext(StreamContext);
  if (!ctx) throw new Error("useStream must be used inside <StreamProvider>");
  return ctx;
}

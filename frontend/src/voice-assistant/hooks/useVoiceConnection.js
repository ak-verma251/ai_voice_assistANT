/**
 * React hook managing the VoiceSocketClient connection lifecycle and reconnects.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { VoiceSocketClient } from "../services/voiceSocket.js";

export function useVoiceConnection({ wsUrl, onEvent, onError } = {}) {
  const [status, setStatus] = useState("disconnected");
  const [sessionInfo, setSessionInfo] = useState(null);
  const clientRef = useRef(null);
  const onEventRef = useRef(onEvent);
  const onErrorRef = useRef(onError);

  onEventRef.current = onEvent;
  onErrorRef.current = onError;

  const ensureClient = useCallback(() => {
    if (!clientRef.current) {
      clientRef.current = new VoiceSocketClient({
        wsUrl,
        onStatusChange: (nextStatus) => setStatus(nextStatus),
        onEvent: (evt) => {
          if (evt.type === "session.ready") {
            setSessionInfo(evt);
          }
          onEventRef.current?.(evt);
        },
        onError: (err) => onErrorRef.current?.(err)
      });
    }
    return clientRef.current;
  }, [wsUrl]);

  const connect = useCallback(
    (sessionConfig) => {
      const client = ensureClient();
      client.connect(sessionConfig);
    },
    [ensureClient]
  );

  const reconnect = useCallback(
    (fallbackSessionConfig) => {
      const client = ensureClient();
      if (client.lastSessionConfig) {
        client.reconnect();
      } else if (fallbackSessionConfig) {
        client.connect(fallbackSessionConfig);
      }
    },
    [ensureClient]
  );

  const disconnect = useCallback((reason) => {
    clientRef.current?.disconnect(reason);
  }, []);

  useEffect(() => {
    return () => {
      clientRef.current?.disconnect("unmount");
    };
  }, []);

  return {
    status,
    sessionInfo,
    clientRef,
    connect,
    reconnect,
    disconnect
  };
}

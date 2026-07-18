"use client";

import { useEffect, useRef, useState } from "react";

const UPDATE_CHECK_INTERVAL_MS = 60 * 60 * 1000;

export function PwaManager() {
  const [online, setOnline] = useState(true);
  const refreshing = useRef(false);

  useEffect(() => {
    const updateNetworkState = () => setOnline(navigator.onLine);
    updateNetworkState();
    window.addEventListener("online", updateNetworkState);
    window.addEventListener("offline", updateNetworkState);

    const standalone =
      window.matchMedia("(display-mode: standalone)").matches ||
      Boolean((navigator as Navigator & { standalone?: boolean }).standalone);
    document.documentElement.dataset.displayMode = standalone ? "standalone" : "browser";
    document.documentElement.dataset.pwaStatus = "registering";

    if (!("serviceWorker" in navigator)) {
      document.documentElement.dataset.pwaStatus = "unsupported";
      return () => {
        window.removeEventListener("online", updateNetworkState);
        window.removeEventListener("offline", updateNetworkState);
      };
    }

    let registration: ServiceWorkerRegistration | undefined;
    let interval: ReturnType<typeof setInterval> | undefined;
    let checkForUpdate: (() => void) | undefined;

    const activateWaitingWorker = (worker: ServiceWorker | null) => {
      worker?.postMessage({ type: "SKIP_WAITING" });
    };

    const register = async () => {
      try {
        registration = await navigator.serviceWorker.register("/sw.js", {
          scope: "/",
          updateViaCache: "none",
        });
        document.documentElement.dataset.pwaStatus = "registered";

        activateWaitingWorker(registration.waiting);
        registration.addEventListener("updatefound", () => {
          const installing = registration?.installing;
          installing?.addEventListener("statechange", () => {
            if (installing.state === "installed" && navigator.serviceWorker.controller) {
              activateWaitingWorker(registration?.waiting ?? null);
            }
          });
        });

        checkForUpdate = () => {
          if (document.visibilityState === "visible" && navigator.onLine) {
            void registration?.update();
          }
        };
        document.addEventListener("visibilitychange", checkForUpdate);
        interval = setInterval(checkForUpdate, UPDATE_CHECK_INTERVAL_MS);
      } catch (error) {
        document.documentElement.dataset.pwaStatus = "error";
        console.warn("Mergepath service worker registration failed", error);
      }
    };

    const controllerChanged = () => {
      if (refreshing.current) return;
      refreshing.current = true;
      window.location.reload();
    };

    navigator.serviceWorker.addEventListener("controllerchange", controllerChanged);
    void register();

    return () => {
      window.removeEventListener("online", updateNetworkState);
      window.removeEventListener("offline", updateNetworkState);
      navigator.serviceWorker.removeEventListener("controllerchange", controllerChanged);
      if (checkForUpdate) document.removeEventListener("visibilitychange", checkForUpdate);
      if (interval) clearInterval(interval);
    };
  }, []);

  if (online) return null;

  return (
    <div className="offline-banner" role="status" aria-live="polite">
      You are offline. Live dashboard data will refresh when the connection returns.
    </div>
  );
}

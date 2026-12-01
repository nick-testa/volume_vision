import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { Calibration } from "../types";

export const BOWL_COLOR = "#34d399";

export function useCalibration() {
  const [calibration, setCalibration] = useState<Calibration | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    api.getCalibration().then(setCalibration).catch((e) => setError(String(e)));
  }, []);
  useEffect(reload, [reload]);

  /** Run a calibration API call and keep the returned state. */
  const run = useCallback(async (call: () => Promise<Calibration>) => {
    setError(null);
    try {
      setCalibration(await call());
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    }
  }, []);

  return { calibration, error, reload, run };
}

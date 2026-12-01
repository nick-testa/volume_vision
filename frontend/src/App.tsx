import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { StreamProvider } from "./context/StreamContext";
import { CalibrationPage } from "./pages/CalibrationPage";
import { CameraPage } from "./pages/CameraPage";
import { VolumePage } from "./pages/VolumePage";

export default function App() {
  return (
    <StreamProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/camera" element={<CameraPage />} />
            <Route path="/calibration" element={<CalibrationPage />} />
            <Route path="/volume" element={<VolumePage />} />
            <Route path="*" element={<Navigate to="/volume" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </StreamProvider>
  );
}

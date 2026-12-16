import { GuidePage } from "./pages/GuidePage";
import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { CapturePage } from "./pages/CapturePage";
import { ConnectPage } from "./pages/ConnectPage";
import { ModelsPage } from "./pages/ModelsPage";
import { MqttLogPage } from "./pages/MqttLogPage";
import { InferencePage } from "./pages/InferencePage";
import { SkuPage } from "./pages/SkuPage";
import { StationPage } from "./pages/StationPage";
import { WavesPage } from "./pages/WavesPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route path="/" element={<Navigate to="/connect" replace />} />
        <Route path="/station" element={<StationPage />} />
        <Route path="/capture" element={<CapturePage />} />
        <Route path="/skus" element={<SkuPage />} />
        <Route path="/waves" element={<WavesPage />} />
        <Route path="/models" element={<ModelsPage />} />
        <Route path="/inference" element={<InferencePage />} />
        <Route path="/connect" element={<ConnectPage />} />
        <Route path="/mqtt" element={<MqttLogPage />} />
        <Route path="/guide" element={<GuidePage />} />
        <Route path="*" element={<Navigate to="/connect" replace />} />
      </Route>
    </Routes>
  );
}

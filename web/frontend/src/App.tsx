import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { CapturePage } from "./pages/CapturePage";
import { ConnectPage } from "./pages/ConnectPage";
import { InferencePage } from "./pages/InferencePage";
import { SkuPage } from "./pages/SkuPage";
import { StationPage } from "./pages/StationPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route path="/" element={<StationPage />} />
        <Route path="/capture" element={<CapturePage />} />
        <Route path="/skus" element={<SkuPage />} />
        <Route path="/inference" element={<InferencePage />} />
        <Route path="/connect" element={<ConnectPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

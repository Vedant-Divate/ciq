import {BrowserRouter, Navigate, Route, Routes} from 'react-router-dom';
import {AppWorkspacePage} from '@/src/pages/AppWorkspacePage';
import {LandingPage} from '@/src/pages/LandingPage';

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/app" element={<AppWorkspacePage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

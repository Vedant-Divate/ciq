import {BrowserRouter, Navigate, Route, Routes} from 'react-router-dom';
import {DemoPhase2Provider} from '@/src/lib/demo';
import {AppWorkspacePage} from '@/src/pages/AppWorkspacePage';
import {InstallPage} from '@/src/pages/InstallPage';
import {LandingPage} from '@/src/pages/LandingPage';
import {OnboardingPage} from '@/src/pages/OnboardingPage';
import {RepositoriesPage} from '@/src/pages/RepositoriesPage';
import {SignInPage} from '@/src/pages/SignInPage';

export function AppRoutes() {
  return (
    <DemoPhase2Provider>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/app" element={<AppWorkspacePage />} />
        <Route path="/signin" element={<SignInPage />} />
        <Route path="/install" element={<InstallPage />} />
        <Route path="/onboarding" element={<OnboardingPage />} />
        <Route
          path="/workspaces/:workspaceId/repositories"
          element={<RepositoriesPage />}
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </DemoPhase2Provider>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

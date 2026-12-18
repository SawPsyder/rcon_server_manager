import { lazy, Suspense } from "react";
import { Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth";
import Layout from "./components/Layout";
import LoginPage from "./pages/LoginPage";

const AccountPage = lazy(() => import("./pages/AccountPage"));
const OverviewPage = lazy(() => import("./pages/OverviewPage"));
const PlayersPage = lazy(() => import("./pages/PlayersPage"));
const ResetPasswordPage = lazy(() => import("./pages/ResetPasswordPage"));
const ServerDetailPage = lazy(() => import("./pages/ServerDetailPage"));
const ServersPage = lazy(() => import("./pages/ServersPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const ServerMapPage = lazy(() => import("./pages/ServerMapPage"));
const SharedChartPage = lazy(() => import("./pages/SharedChartPage"));
const SharedMapPage = lazy(() => import("./pages/SharedMapPage"));
const SharedStatsPage = lazy(() => import("./pages/SharedStatsPage"));
const SchedulesPage = lazy(() => import("./pages/SchedulesPage"));
const UsersPage = lazy(() => import("./pages/UsersPage"));

function Loading() {
  return (
    <div className="center-screen">
      <div className="spinner" />
      <p>Loading…</p>
    </div>
  );
}

function Protected({ admin = false }: { admin?: boolean }) {
  const { loading, authenticated, isAdmin } = useAuth();
  if (loading) return <Loading />;
  if (!authenticated) return <Navigate to="/login" replace />;
  if (admin && !isAdmin) {
    return (
      <section className="card">
        <h2>Not available</h2>
        <p className="muted">
          This page is for administrators. Ask an administrator if you need access.
        </p>
      </section>
    );
  }
  return <Outlet />;
}

export default function App() {
  // Remount when the server or token changes so pending requests, selections
  // and forms from the previous page never carry over to another server.
  const { pathname } = useLocation();
  return (
    <Suspense fallback={<Loading />}>
      <Routes>
        <Route path="/share/c/:token" element={<SharedChartPage key={pathname} />} />
        <Route path="/share/m/:token" element={<SharedMapPage key={pathname} />} />
        <Route path="/share/s/:token" element={<SharedStatsPage key={pathname} />} />
        <Route path="/share/*" element={<div className="center-screen">Invalid share link</div>} />

        {/* Public embeds never need to fetch account information. */}
        <Route element={<AuthProvider><Outlet /></AuthProvider>}>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/invite/:token" element={<ResetPasswordPage key={pathname} invite />} />
          <Route path="/reset/:token" element={<ResetPasswordPage key={pathname} />} />
          <Route element={<Protected />}>
            <Route path="/server/:serverId/map" element={<ServerMapPage key={pathname} />} />
            <Route path="/" element={<Layout />}>
              <Route index element={<OverviewPage />} />
              <Route path="players" element={<PlayersPage />} />
              <Route path="server/:serverId" element={<ServerDetailPage key={pathname} />} />
              <Route path="account" element={<AccountPage />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route element={<Protected admin />}>
                <Route path="servers" element={<ServersPage />} />
                <Route path="users" element={<UsersPage />} />
                <Route path="schedules" element={<SchedulesPage />} />
              </Route>
            </Route>
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}

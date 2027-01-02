import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { Bot, Box, Inbox, LogOut, Settings, Shield } from "lucide-react";
import { api } from "@/lib/api";
import { LoginPage } from "@/features/auth/LoginPage";
import { NodesPage } from "@/features/nodes/NodesPage";
import { NodeDetailPage } from "@/features/nodes/NodeDetailPage";
import { InboxPage } from "@/features/inbox/InboxPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { CopilotDrawer } from "@/features/copilot/CopilotDrawer";
import { Badge, Button } from "@/components/ui/primitives";

const ALLOWED_DP_TOKEN_PREFIX = "--dp-";

export function AppShell({ lanMode }: { lanMode: boolean }) {
  const queryClient = useQueryClient();
  const [copilotOpen, setCopilotOpen] = useState(false);
  const appliedCssTokensRef = useRef<string[]>([]);

  const proposalsQuery = useQuery({
    queryKey: ["proposals", "pending"],
    queryFn: () => api.listProposals("pending"),
  });
  const appearanceQuery = useQuery({
    queryKey: ["appearance-active"],
    queryFn: api.getActiveAppearance,
  });
  const pendingCount = proposalsQuery.data?.items.length ?? 0;

  useEffect(() => {
    const rootStyle = document.documentElement.style;
    const prevKeys = appliedCssTokensRef.current;
    for (const key of prevKeys) {
      rootStyle.removeProperty(key);
    }
    const nextTokens = appearanceQuery.data?.tokens ?? {};
    const applied: string[] = [];
    for (const [key, val] of Object.entries(nextTokens)) {
      if (key.startsWith(ALLOWED_DP_TOKEN_PREFIX) && typeof val === "string" && val.trim()) {
        rootStyle.setProperty(key, val.trim());
        applied.push(key);
      }
    }
    appliedCssTokensRef.current = applied;
    return () => {
      for (const key of appliedCssTokensRef.current) {
        rootStyle.removeProperty(key);
      }
      appliedCssTokensRef.current = [];
    };
  }, [appearanceQuery.data]);

  const handleLogout = async () => {
    await api.logout();
    queryClient.invalidateQueries({ queryKey: ["auth-status"] });
  };

  const navItems = [
    { to: "/", label: "节点库", icon: Box, end: true },
    { to: "/inbox", label: "收件箱", icon: Inbox, badge: pendingCount },
    { to: "/settings", label: "设置", icon: Settings },
  ];

  return (
    <div
      className="min-h-screen bg-slate-50 flex flex-col md:flex-row pb-16 md:pb-0"
      style={{
        backgroundColor: "var(--dp-bg, #f8fafc)",
        color: "var(--dp-text, #0f172a)",
      }}
    >
      {/* Desktop Sidebar */}
      <aside
        className="hidden md:flex md:w-60 md:flex-col border-r border-slate-200 bg-white p-4 justify-between"
        style={{
          backgroundColor: "var(--dp-sidebar-bg, #ffffff)",
          borderColor: "var(--dp-border, #e2e8f0)",
        }}
      >
        <div className="space-y-6">
          <div className="flex items-center gap-2.5 px-2">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-900 text-sky-400">
              <Shield className="h-5 w-5" />
            </div>
            <div>
              <div className="text-sm font-bold text-slate-900">DeerPort</div>
              <div className="text-[11px] text-slate-500">
                {lanMode ? "Local-First · LAN" : "Local-First"}
              </div>
            </div>
          </div>

          <nav className="space-y-1">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `flex items-center justify-between rounded-lg px-3 py-2 text-sm font-medium transition ${
                    isActive
                      ? "bg-slate-900 text-white"
                      : "text-slate-700 hover:bg-slate-100"
                  }`
                }
              >
                <span className="inline-flex items-center gap-2.5">
                  <item.icon className="h-4 w-4" />
                  {item.label}
                </span>
                {item.badge ? <Badge tone="amber">{item.badge}</Badge> : null}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="space-y-1.5">
          <Button
            variant={copilotOpen ? "primary" : "outline"}
            size="sm"
            onClick={() => setCopilotOpen((v) => !v)}
            className="w-full justify-start"
          >
            <Bot className="h-4 w-4" /> AI 副驾
          </Button>
          <Button variant="ghost" size="sm" onClick={handleLogout} className="w-full justify-start">
            <LogOut className="h-4 w-4" /> 锁定退出
          </Button>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 max-w-6xl w-full mx-auto p-4 sm:p-6">
        <Routes>
          <Route path="/" element={<NodesPage />} />
          <Route path="/nodes/:nodeId" element={<NodeDetailPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </main>

      {/* Mobile Bottom Tab Bar */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 border-t border-slate-200 bg-white flex justify-around py-2 z-40">
        {navItems.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 text-[11px] font-medium px-3 py-1 ${
                isActive ? "text-indigo-600" : "text-slate-500"
              }`
            }
          >
            <item.icon className="h-5 w-5" />
            <span>
              {item.label}
              {item.badge ? ` (${item.badge})` : ""}
            </span>
          </NavLink>
        ))}
        <button
          type="button"
          onClick={() => setCopilotOpen((v) => !v)}
          className={`flex flex-col items-center gap-0.5 text-[11px] font-medium px-3 py-1 cursor-pointer ${
            copilotOpen ? "text-indigo-600" : "text-slate-500"
          }`}
        >
          <Bot className="h-5 w-5" />
          <span>AI 副驾</span>
        </button>
      </nav>

      <CopilotDrawer open={copilotOpen} onClose={() => setCopilotOpen(false)} />
    </div>
  );
}

export function App() {
  const queryClient = useQueryClient();
  const authQuery = useQuery({
    queryKey: ["auth-status"],
    queryFn: api.getAuthStatus,
    retry: false,
  });

  if (authQuery.isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-slate-500">
        正在连接本地 DeerPort 服务...
      </div>
    );
  }

  const status = authQuery.data;
  if (!status || !status.authenticated) {
    return (
      <LoginPage
        initialized={Boolean(status?.initialized)}
        lanMode={Boolean(status?.lan_mode)}
        onAuthenticated={() => queryClient.invalidateQueries({ queryKey: ["auth-status"] })}
      />
    );
  }

  return (
    <BrowserRouter>
      <AppShell lanMode={status.lan_mode} />
    </BrowserRouter>
  );
}

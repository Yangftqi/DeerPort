import React, { useState } from "react";
import { Shield, Lock, Wifi } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

interface LoginPageProps {
  initialized: boolean;
  lanMode: boolean;
  onAuthenticated: () => void;
}

export function LoginPage({ initialized, lanMode, onAuthenticated }: LoginPageProps) {
  const [passcode, setPasscode] = useState("");
  const [confirmPasscode, setConfirmPasscode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!initialized && passcode !== confirmPasscode) {
      setError("两次输入的口令不一致");
      return;
    }
    setSubmitting(true);
    try {
      if (initialized) {
        await api.login(passcode);
      } else {
        await api.setupPasscode(passcode);
      }
      onAuthenticated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "认证失败，请重试");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-100 via-slate-50 to-indigo-50/40 p-4">
      <Card className="w-full max-w-md p-6 sm:p-8 space-y-6">
        <div className="space-y-2 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-900 text-sky-400">
            <Shield className="h-6 w-6" />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">DeerPort</h1>
          <p className="text-sm text-slate-500">
            {initialized
              ? "输入个人口令解锁你的本地知识与数字资产库"
              : "首次启动：设置本地单用户访问口令（至少 4 位）"}
          </p>
          <div className="flex justify-center gap-2 pt-1">
            <Badge tone="emerald">Local-First 本地优先</Badge>
            <Badge tone={lanMode ? "indigo" : "slate"}>
              <Wifi className="h-3 w-3" />
              {lanMode ? "受信任局域网模式" : "仅本机回环模式"}
            </Badge>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-slate-600" htmlFor="passcode-input">
              {initialized ? "访问口令" : "设置口令"}
            </label>
            <Input
              id="passcode-input"
              type="password"
              autoFocus
              required
              minLength={4}
              placeholder="输入口令 / PIN"
              value={passcode}
              onChange={(e) => setPasscode(e.target.value)}
            />
          </div>

          {!initialized && (
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-slate-600" htmlFor="confirm-input">
                确认口令
              </label>
              <Input
                id="confirm-input"
                type="password"
                required
                minLength={4}
                placeholder="再次输入口令"
                value={confirmPasscode}
                onChange={(e) => setConfirmPasscode(e.target.value)}
              />
            </div>
          )}

          {error && (
            <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
              {error}
            </div>
          )}

          <Button type="submit" className="w-full" size="lg" disabled={submitting}>
            <Lock className="h-4 w-4" />
            {submitting
              ? "验证中..."
              : initialized
                ? "解锁进入"
                : "初始化口令并进入"}
          </Button>
        </form>
      </Card>
    </div>
  );
}

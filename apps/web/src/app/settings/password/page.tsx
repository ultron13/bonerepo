"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Input } from "@/components/form";
import { NewPassword } from "@/components/new-password";
import { Card, Empty } from "@/components/ui";
import { api, changePassword } from "@/lib/api";
import type { Me } from "@/lib/types";

export default function PasswordPage() {
  const [current, setCurrent] = useState("");
  const [changed, setChanged] = useState(false);
  const me = useQuery({ queryKey: ["me"], queryFn: () => api.get<Me>("/api/v1/auth/me") });

  return (
    <main className="mx-auto max-w-lg space-y-6">
      <div>
        <Link className="text-sm text-accent hover:underline" href="/">
          ← Runs
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-slate-100">Your password</h1>
        {me.data ? <p className="mt-2 text-sm text-muted">For {me.data.email}</p> : null}
      </div>
      <Card>
        {me.isError ? (
          <p className="py-6 text-center text-sm text-fail">{me.error.message}</p>
        ) : !me.data ? (
          <Empty>Loading…</Empty>
        ) : me.data.signsInWith === "PROVIDER" ? (
          <Empty>You sign in through your identity provider. Change your password there.</Empty>
        ) : (
          <>
            {changed ? (
              <p
                role="status"
                className="mb-4 rounded-sm border border-accent/40 bg-accent/10 p-3 text-sm text-slate-200"
              >
                Your password is changed. Everywhere else you were signed in, you have to sign in
                again.
              </p>
            ) : null}
            <NewPassword
              submit="Change password"
              onChosen={async (chosen) => {
                setChanged(false);
                await changePassword(current, chosen);
                setCurrent("");
                setChanged(true);
              }}
            >
              <Input
                label="Current password"
                type="password"
                autoComplete="current-password"
                value={current}
                onChange={setCurrent}
              />
            </NewPassword>
          </>
        )}
      </Card>
    </main>
  );
}

"use client";

import { useState, type ReactNode } from "react";

import { Form, Input } from "@/components/form";

/** Twice, because nobody can see what they typed. The rules are the server's, and what it
 * refuses is shown as it says it. */
export function NewPassword({
  submit,
  onChosen,
  children,
}: {
  submit: string;
  onChosen: (password: string) => Promise<void>;
  children?: ReactNode;
}) {
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  return (
    <Form
      submit={submit}
      onSubmit={async () => {
        if (first !== second) throw new Error("The two are not the same.");
        await onChosen(first);
        setFirst("");
        setSecond("");
      }}
    >
      {children}
      <Input
        label="New password"
        type="password"
        autoComplete="new-password"
        value={first}
        onChange={setFirst}
        hint="At least 12 characters. A few words are easier to remember than a mix of signs."
      />
      <Input
        label="Once more"
        type="password"
        autoComplete="new-password"
        value={second}
        onChange={setSecond}
      />
    </Form>
  );
}

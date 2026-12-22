"use client";

import { createContext, useContext } from "react";
import type { UserOut } from "@/lib/api";

export const UserContext = createContext<UserOut | null>(null);

/** The signed-in user. Only use inside the authenticated app shell. */
export function useUser(): UserOut {
  const u = useContext(UserContext);
  if (!u) throw new Error("useUser() used outside the authenticated app shell");
  return u;
}

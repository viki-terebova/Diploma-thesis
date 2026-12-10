// The screens only for a signed-in person when sign-in is on.
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, type ReactNode } from "react";
import { ApiError, getSession, SIGN_IN_PATH, type SignedIn } from "@/api/client";
import logoDark from "@/assets/ariadne-logo-dark.png";
import logoLight from "@/assets/ariadne-logo-light.png";
import { Button, buttonVariants } from "@/components/ui/button";
import { SIGN_IN_LABEL } from "@/lib/labels";
import { SESSION_KEY } from "@/lib/queryClient";

const SessionContext = createContext<SignedIn | null>(null);

export function useSession(): SignedIn | null {
  return useContext(SessionContext);
}

function Screen({ children }: { children: ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="flex w-full max-w-sm flex-col items-center gap-5 rounded-xl border bg-card p-8 text-center text-card-foreground shadow-sm">
        <img src={logoLight} alt="Ariadne" className="size-14 rounded-xl ring-1 ring-border dark:hidden" />
        <img src={logoDark} alt="" aria-hidden className="hidden size-14 rounded-xl ring-1 ring-border dark:block" />
        {children}
      </div>
    </main>
  );
}

export default function SessionGate({ children }: { children: ReactNode }) {
  const session = useQuery({ queryKey: SESSION_KEY, queryFn: getSession });

  if (session.error instanceof ApiError && session.error.status === 401) {
    return (
      <Screen>
        <div className="flex flex-col gap-1.5">
          <h1 className="text-xl font-semibold tracking-tight">Ariadne</h1>
          <p className="text-sm text-muted-foreground">Sign in with the account of your organisation to see the proposals of your teams.</p>
        </div>
        <a href={SIGN_IN_PATH} className={buttonVariants({ className: "w-full" })}>{SIGN_IN_LABEL}</a>
      </Screen>
    );
  }
  if (session.error) {
    return (
      <Screen>
        <div className="flex flex-col gap-1.5">
          <h1 className="text-xl font-semibold tracking-tight">Ariadne is not available</h1>
          <p role="alert" className="text-sm text-muted-foreground">{session.error.message}</p>
        </div>
        <Button variant="outline" className="w-full" onClick={() => void session.refetch()}>Try again</Button>
      </Screen>
    );
  }
  if (!session.data) return null;

  const signedIn = "name" in session.data ? session.data : null;
  return <SessionContext.Provider value={signedIn}>{children}</SessionContext.Provider>;
}

import { Loader2 } from "lucide-react";

export function OpeningStudio() {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-background p-6">
      <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 aria-hidden="true" className="h-4 w-4 text-primary motion-safe:animate-spin" />
        Opening CEQ Studio…
      </div>
    </main>
  );
}

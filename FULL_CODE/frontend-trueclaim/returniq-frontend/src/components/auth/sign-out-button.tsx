"use client";

import { useRouter } from "next/navigation";
import { clearDemoSession } from "@/services/demo-auth";

export default function SignOutButton({ className }: { className?: string }) {
  const router = useRouter();

  return (
    <button
      className={className}
      type="button"
      onClick={() => {
        clearDemoSession();
        router.replace("/login");
      }}
    >
      Sign out
    </button>
  );
}

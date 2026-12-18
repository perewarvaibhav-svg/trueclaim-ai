"use client";

import { useState } from "react";
import Link from "next/link";

export default function MobileMenu() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="mobile-menu-toggle" type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={open ? "Close menu" : "Open menu"}>
        <span /><span />
      </button>
      {open && (
        <nav className="mobile-nav" aria-label="Mobile navigation">
          <a href="#features" onClick={() => setOpen(false)}>Features</a>
          <a href="#technology" onClick={() => setOpen(false)}>Technology</a>
          <a href="#about" onClick={() => setOpen(false)}>About</a>
          <Link href="/login" onClick={() => setOpen(false)}>Sign in <span aria-hidden="true">→</span></Link>
        </nav>
      )}
    </>
  );
}

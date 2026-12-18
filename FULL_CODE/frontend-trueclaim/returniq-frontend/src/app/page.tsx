import Link from "next/link";
import Globe from "@/components/globe";
import MobileMenu from "@/components/mobile-menu";

const links = [
  ["Features", "#features"],
  ["Technology", "#technology"],
  ["About", "#about"],
];

export default function Home() {
  return (
    <main>
      <header className="site-header">
        <Link className="brand" href="/" aria-label="ReturnIQ home">
          <span className="brand-mark" aria-hidden="true">R</span>
          <span>Return<span className="brand-accent">IQ</span></span>
        </Link>
        <nav className="desktop-nav" aria-label="Main navigation">
          {links.map(([label, href]) => <a href={href} key={label}>{label}</a>)}
        </nav>
        <div className="header-actions">
          <Link className="header-signin" href="/login">Sign in</Link>
          <Link className="button button-small" href="/login">Get started <span aria-hidden="true">↗</span></Link>
        </div>
        <MobileMenu />
      </header>

      <section className="hero-section" aria-labelledby="hero-title">
        <div className="hero-copy">
          <div className="eyebrow"><span className="eyebrow-dot" /> INTELLIGENCE FOR A CONNECTED WORLD</div>
          <h1 id="hero-title">See the whole picture.<br /><span>Find what matters.</span></h1>
          <p className="hero-description">
            ReturnIQ brings global signals into focus, helping your team connect
            the dots and move forward with clarity.
          </p>
          <div className="hero-actions">
            <Link className="button" href="/login">Explore the platform <span aria-hidden="true">→</span></Link>
            <a className="text-link" href="#features">Discover what&apos;s possible <span aria-hidden="true">↓</span></a>
          </div>
          <div className="hero-proof">
            <div className="proof-avatars" aria-hidden="true"><span>AM</span><span>JL</span><span>RK</span><span>+</span></div>
            <p><strong>Clarity across borders.</strong><br />Built for teams that think globally.</p>
          </div>
        </div>

        <div className="globe-stage">
          <div className="orbit orbit-one" aria-hidden="true" />
          <div className="orbit orbit-two" aria-hidden="true" />
          <Globe showClouds initialAltitude={1.35} />
          <div className="float-card signal-card">
            <span className="card-icon signal-icon" aria-hidden="true">↗</span>
            <div><span className="card-label">ILLUSTRATIVE NETWORK</span><strong>Sample routes only</strong></div>
          </div>
          <div className="float-card region-card">
            <span className="region-indicator" aria-hidden="true" />
            <div><span className="card-label">REGION PREVIEW</span><strong>Pacific Rim</strong></div>
            <span className="card-chevron" aria-hidden="true">↗</span>
          </div>
          <div className="globe-caption"><span className="caption-line" /> A clearer view of what connects us</div>
        </div>
        <div className="hero-footnote"><span>01</span> INTELLIGENCE WITHOUT BORDERS</div>
      </section>

      <section className="intro-section" id="about">
        <div className="section-kicker">A WIDER PERSPECTIVE</div>
        <div className="intro-content">
          <h2>Complexity is everywhere.<br /><span>Clarity should be, too.</span></h2>
          <p>When the world moves quickly, context makes all the difference. ReturnIQ helps bring a more connected perspective to the decisions that matter.</p>
        </div>
        <a className="round-link" href="#features" aria-label="Explore features">↓</a>
      </section>

      <section className="features-section" id="features">
        <div className="section-heading">
          <div><div className="section-kicker">MADE FOR THE BIGGER PICTURE</div><h2>Insight that moves<br />you <span>forward.</span></h2></div>
          <p>A thoughtful way to explore signals, uncover connections, and see your next step with confidence.</p>
        </div>
        <div className="feature-grid">
          <article className="feature-card">
            <div className="feature-number">01</div><div className="feature-symbol" aria-hidden="true">⌖</div>
            <h3>See across regions</h3><p>Bring geographic context into view and follow the connections that span the map.</p>
            <Link href="/login" aria-label="Explore global perspective">Explore <span aria-hidden="true">→</span></Link>
          </article>
          <article className="feature-card">
            <div className="feature-number">02</div><div className="feature-symbol" aria-hidden="true">⌁</div>
            <h3>Connect the signals</h3><p>Turn scattered information into a clearer picture your whole team can understand.</p>
            <Link href="/login" aria-label="Explore connected signals">Explore <span aria-hidden="true">→</span></Link>
          </article>
          <article className="feature-card">
            <div className="feature-number">03</div><div className="feature-symbol" aria-hidden="true">↗</div>
            <h3>Move with confidence</h3><p>Make room for better questions and more informed next steps, wherever they lead.</p>
            <Link href="/login" aria-label="Explore confident decisions">Explore <span aria-hidden="true">→</span></Link>
          </article>
        </div>
      </section>

      <section className="technology-section" id="technology">
        <div className="technology-art" aria-hidden="true">
          <div className="tech-orbit tech-orbit-a" /><div className="tech-orbit tech-orbit-b" />
          <span className="tech-core">R<span>IQ</span></span>
          <span className="tech-node tech-node-a">SIGNALS</span>
          <span className="tech-node tech-node-b">CONTEXT</span>
          <span className="tech-node tech-node-c">INSIGHT</span>
        </div>
        <div className="technology-copy">
          <div className="section-kicker">BUILT FOR CONNECTION</div>
          <h2>Technology with<br /><span>perspective.</span></h2>
          <p>Useful intelligence starts with a view that feels connected. ReturnIQ is designed to help people explore information in context—not in isolation.</p>
          <Link className="text-link" href="/login">Open ReturnIQ <span aria-hidden="true">→</span></Link>
        </div>
      </section>

      <section className="closing-section">
        <div className="closing-orb" aria-hidden="true" />
        <div className="section-kicker">YOUR NEXT PERSPECTIVE STARTS HERE</div>
        <h2>Ready to see<br /><span>what connects?</span></h2>
        <p>Step into a more connected view of the world.</p>
        <Link className="button" href="/login">Get started <span aria-hidden="true">→</span></Link>
      </section>

      <footer className="site-footer">
        <Link className="brand" href="/" aria-label="ReturnIQ home"><span className="brand-mark" aria-hidden="true">R</span><span>Return<span className="brand-accent">IQ</span></span></Link>
        <p>Clarity for a connected world.</p>
        <div><a href="#features">Features</a><a href="#technology">Technology</a><Link href="/login">Sign in</Link></div>
        <span className="copyright">© 2026 ReturnIQ</span>
      </footer>
    </main>
  );
}

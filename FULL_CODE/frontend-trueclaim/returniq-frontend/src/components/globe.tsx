"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import type { GlobeMethods } from "react-globe.gl";
import * as THREE from "three";

type Location = {
  name: string;
  region: string;
  value: string;
  lat: number;
  lng: number;
  altitude: number;
  radius: number;
  color: string;
  label: string;
};

type Connection = {
  name: string;
  startLat: number;
  startLng: number;
  endLat: number;
  endLng: number;
  altitude: number;
  colors: [string, string];
};

const locations: Location[] = [
  { name: "San Francisco", value: "Pacific Rim", region: "Pacific Rim", lat: 37.77, lng: -122.42, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "San Francisco · Pacific Rim · illustrative" },
  { name: "London", value: "Europe & Atlantic", region: "Europe & Atlantic", lat: 51.51, lng: -0.13, altitude: 0.035, radius: 0.3, color: "#ffffff", label: "London · Europe & Atlantic · illustrative" },
  { name: "Singapore", value: "Southeast Asia", region: "Southeast Asia", lat: 1.35, lng: 103.82, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "Singapore · Southeast Asia · illustrative" },
  { name: "Nairobi", value: "East Africa", region: "East Africa", lat: -1.29, lng: 36.82, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "Nairobi · East Africa · illustrative" },
  { name: "Sao Paulo", value: "South America", region: "South America", lat: -23.55, lng: -46.63, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "Sao Paulo · South America · illustrative" },
  { name: "Dubai", value: "Middle East", region: "Middle East", lat: 25.2, lng: 55.27, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "Dubai · Middle East · illustrative" },
  { name: "Tokyo", value: "East Asia", region: "East Asia", lat: 35.68, lng: 139.69, altitude: 0.035, radius: 0.24, color: "#bceeff", label: "Tokyo · East Asia · illustrative" },
];

const connections: Connection[] = [
  { name: "San Francisco to London", startLat: 37.77, startLng: -122.42, endLat: 51.51, endLng: -0.13, altitude: 0.2, colors: ["#41c7f5", "#8d7ce2"] },
  { name: "London to Singapore", startLat: 51.51, startLng: -0.13, endLat: 1.35, endLng: 103.82, altitude: 0.22, colors: ["#70d9ff", "#587fdf"] },
  { name: "Singapore to Nairobi", startLat: 1.35, startLng: 103.82, endLat: -1.29, endLng: 36.82, altitude: 0.16, colors: ["#42c7e9", "#9381e7"] },
  { name: "Nairobi to Sao Paulo", startLat: -1.29, startLng: 36.82, endLat: -23.55, endLng: -46.63, altitude: 0.2, colors: ["#6ad5f5", "#8c78d8"] },
  { name: "Sao Paulo to San Francisco", startLat: -23.55, startLng: -46.63, endLat: 37.77, endLng: -122.42, altitude: 0.22, colors: ["#43c4f2", "#8975d7"] },
  { name: "London to Dubai", startLat: 51.51, startLng: -0.13, endLat: 25.2, endLng: 55.27, altitude: 0.16, colors: ["#59c9ee", "#8878dc"] },
  { name: "Dubai to Singapore", startLat: 25.2, startLng: 55.27, endLat: 1.35, endLng: 103.82, altitude: 0.14, colors: ["#65d4f4", "#8579dc"] },
  { name: "Singapore to Tokyo", startLat: 1.35, startLng: 103.82, endLat: 35.68, endLng: 139.69, altitude: 0.17, colors: ["#52c9f0", "#927de1"] },
  { name: "Tokyo to San Francisco", startLat: 35.68, startLng: 139.69, endLat: 37.77, endLng: -122.42, altitude: 0.2, colors: ["#63d5f8", "#8177d9"] },
];

const InteractiveGlobe = dynamic(() => import("react-globe.gl"), {
  ssr: false,
  loading: () => null,
});

export const globeRegions = locations.map(({ name, value }) => ({ name, value }));

function isLocation(point: object): point is Location {
  if (!("value" in point)) return false;
  return typeof point.value === "string" && locations.some((location) => location.value === point.value);
}

function interpolateGreatCircle(route: Connection, progress: number) {
  const toVector = (lat: number, lng: number) => {
    const latitude = (lat * Math.PI) / 180;
    const longitude = (lng * Math.PI) / 180;
    return [
      Math.cos(latitude) * Math.cos(longitude),
      Math.cos(latitude) * Math.sin(longitude),
      Math.sin(latitude),
    ];
  };
  const start = toVector(route.startLat, route.startLng);
  const end = toVector(route.endLat, route.endLng);
  const dot = Math.max(-1, Math.min(1, start[0] * end[0] + start[1] * end[1] + start[2] * end[2]));
  const angle = Math.acos(dot);
  const startWeight = angle < 0.0001 ? 1 - progress : Math.sin((1 - progress) * angle) / Math.sin(angle);
  const endWeight = angle < 0.0001 ? progress : Math.sin(progress * angle) / Math.sin(angle);
  const x = start[0] * startWeight + end[0] * endWeight;
  const y = start[1] * startWeight + end[1] * endWeight;
  const z = start[2] * startWeight + end[2] * endWeight;

  return {
    lat: (Math.atan2(z, Math.hypot(x, y)) * 180) / Math.PI,
    lng: (Math.atan2(y, x) * 180) / Math.PI,
  };
}

export default function Globe({
  onRegionSelect,
  selectedRegion,
  showClouds = false,
  initialAltitude = 2.05,
}: {
  onRegionSelect?: (region: string) => void;
  selectedRegion?: string;
  showClouds?: boolean;
  initialAltitude?: number;
} = {}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const globeRef = useRef<GlobeMethods | undefined>(undefined);
  const cloudsRef = useRef<THREE.Mesh | null>(null);
  const [dimensions, setDimensions] = useState({ width: 0, height: 0 });
  const [localSelection, setLocalSelection] = useState("Europe & Atlantic");
  const [particlePhase, setParticlePhase] = useState(0);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">("loading");
  const selected = locations.find((location) => location.value === selectedRegion)
    ?? locations.find((location) => location.value === localSelection)
    ?? locations[1];

  const points = useMemo(() => {
    const locationPoints = locations.map((location) => ({
      ...location,
      color: location.value === selected.value ? "#ffffff" : "#8ce1ff",
      radius: location.value === selected.value ? 0.34 : 0.23,
    }));
    const particles = connections.map((route, index) => {
      const position = interpolateGreatCircle(route, (particlePhase + index / connections.length) % 1);
      return {
        ...position,
        name: `${route.name} illustrative particle`,
        lat: position.lat,
        lng: position.lng,
        altitude: 0.045,
        radius: 0.17,
        color: index % 2 === 0 ? "#a4efff" : "#cab7ff",
        label: `Animated illustrative connection · ${route.name}`,
      };
    });
    return [...locationPoints, ...particles];
  }, [particlePhase, selected.value]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setDimensions({
        width: Math.round(entry.contentRect.width),
        height: Math.round(entry.contentRect.height),
      });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const interval = window.setInterval(() => {
      setParticlePhase((phase) => (phase + 0.012) % 1);
    }, 40);
    return () => window.clearInterval(interval);
  }, []);

  useEffect(() => {
    const timeout = window.setTimeout(() => {
      setLoadState((state) => state === "ready" ? state : "error");
    }, 12000);
    return () => window.clearTimeout(timeout);
  }, []);

  useEffect(() => {
    if (loadState !== "ready" || !globeRef.current) return;
    const globe = globeRef.current;
    const controls = globe.controls();
    globe.renderer().setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    controls.autoRotate = true;
    controls.autoRotateSpeed = 0.28;
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.minDistance = globe.getGlobeRadius() * 1.25;
    controls.maxDistance = globe.getGlobeRadius() * 3.2;
    globe.pointOfView({ lat: 18, lng: 12, altitude: initialAltitude }, 600);

    let disposed = false;
    let animationFrame = 0;
    let cloudGeometry: THREE.SphereGeometry | undefined;
    let cloudMaterial: THREE.MeshPhongMaterial | undefined;
    const textureLoader = showClouds ? new THREE.TextureLoader() : undefined;
    textureLoader?.load(
      "/earth-clouds.png",
      (texture) => {
        if (disposed) {
          texture.dispose();
          return;
        }

        texture.colorSpace = THREE.SRGBColorSpace;
        cloudGeometry = new THREE.SphereGeometry(globe.getGlobeRadius() * 1.006, 64, 64);
        cloudMaterial = new THREE.MeshPhongMaterial({
          map: texture,
          transparent: true,
          opacity: 0.42,
          depthWrite: false,
        });
        const clouds = new THREE.Mesh(cloudGeometry, cloudMaterial);
        cloudsRef.current = clouds;
        globe.scene().add(clouds);
      },
      undefined,
      () => {
        if (!disposed) {
          cloudsRef.current = null;
        }
      },
    );

    const rotateClouds = () => {
      if (cloudsRef.current) cloudsRef.current.rotation.y += 0.00008;
      animationFrame = window.requestAnimationFrame(rotateClouds);
    };
    if (showClouds) animationFrame = window.requestAnimationFrame(rotateClouds);

    return () => {
      disposed = true;
      window.cancelAnimationFrame(animationFrame);
      if (cloudsRef.current) {
        globe.scene().remove(cloudsRef.current);
        cloudsRef.current = null;
      }
      cloudGeometry?.dispose();
      cloudMaterial?.map?.dispose();
      cloudMaterial?.dispose();
      globe.pauseAnimation();
      controls.dispose();
      globe.renderer().dispose();
    };
  }, [initialAltitude, loadState, showClouds]);

  const selectPoint = (point: object) => {
    if (!isLocation(point)) return;
    setLocalSelection(point.value);
    onRegionSelect?.(point.value);
    globeRef.current?.pointOfView({ lat: point.lat, lng: point.lng, altitude: 1.75 }, 700);
  };

  const changeZoom = (change: number) => {
    const current = globeRef.current?.pointOfView();
    const altitude = Math.max(1.05, Math.min(3.1, (current?.altitude ?? 2.05) + change));
    globeRef.current?.pointOfView({ altitude }, 350);
  };

  return (
    <div className="globe-interactive" ref={containerRef} role="group" aria-label="Interactive WebGL Earth with illustrative routes">
      {dimensions.width > 0 && dimensions.height > 0 && (
        <InteractiveGlobe
          ref={globeRef}
          width={dimensions.width}
          height={dimensions.height}
          globeImageUrl="/earth-blue-marble.jpg"
          bumpImageUrl="/earth-topology.png"
          showAtmosphere
          atmosphereColor="#78c9ff"
          atmosphereAltitude={0.17}
          showGraticules
          backgroundColor="rgba(0,0,0,0)"
          pointsData={points}
          pointLat="lat"
          pointLng="lng"
          pointAltitude="altitude"
          pointRadius="radius"
          pointColor="color"
          pointLabel="label"
          pointResolution={10}
          pointsTransitionDuration={0}
          onPointClick={selectPoint}
          arcsData={connections}
          arcStartLat="startLat"
          arcStartLng="startLng"
          arcEndLat="endLat"
          arcEndLng="endLng"
          arcColor="colors"
          arcAltitude="altitude"
          arcStroke={0.48}
          arcDashLength={0.3}
          arcDashGap={1.35}
          arcDashInitialGap={(route) => connections.indexOf(route as Connection) * 0.16}
          arcDashAnimateTime={2400}
          arcLabel={(route) => `${(route as Connection).name} · illustrative route`}
          onGlobeReady={() => setLoadState("ready")}
        />
      )}
      {loadState !== "ready" && (
        <div className={`earth-loading${loadState === "error" ? " is-error" : ""}`} role="status">
          {loadState === "loading" ? "Preparing the local Blue Marble Earth…" : "The 3D Earth could not initialize in this browser."}
        </div>
      )}
      <div className="globe-controls" aria-label="Globe zoom controls">
        <button type="button" onClick={() => changeZoom(-0.2)} aria-label="Zoom in">+</button>
        <button type="button" onClick={() => changeZoom(0.2)} aria-label="Zoom out">−</button>
      </div>
      <div className="globe-selection" aria-live="polite"><span /> {selected.value}</div>
      <div className="globe-hint">DRAG OR TOUCH TO ROTATE <span>·</span> SCROLL TO ZOOM<br />ILLUSTRATIVE ROUTES · NOT LIVE BUSINESS ACTIVITY</div>
    </div>
  );
}

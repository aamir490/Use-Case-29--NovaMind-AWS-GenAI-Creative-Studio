import { useEffect, useRef } from "react";

export function AuroraBackdrop() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    const move = (event: PointerEvent) => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        ref.current?.style.setProperty("--pointer-x", String(event.clientX / window.innerWidth));
        ref.current?.style.setProperty("--pointer-y", String(event.clientY / window.innerHeight));
        ref.current?.style.setProperty("--pointer-shift-x", String((event.clientX / window.innerWidth - .5) * 24) + "px");
        ref.current?.style.setProperty("--pointer-shift-y", String((event.clientY / window.innerHeight - .5) * 24) + "px");
        frame = 0;
      });
    };
    window.addEventListener("pointermove", move, { passive: true });
    return () => { window.removeEventListener("pointermove", move); cancelAnimationFrame(frame); };
  }, []);
  return <div ref={ref} className="aurora-backdrop" aria-hidden="true"><i className="aurora-blob one"/><i className="aurora-blob two"/><i className="aurora-blob three"/><i className="aurora-grid"/><span className="particle-field">{Array.from({ length: 14 }, (_, index) => <i key={index}/>)}</span></div>;
}

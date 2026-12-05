import { useRef, useState } from "react";
import { Image as KonvaImage, Layer, Line, Stage } from "react-konva";
import Konva from "konva";
import { motion } from "motion/react";
import { Eraser, Eye, LoaderCircle, Redo2, Undo2, Upload, ZoomIn, ZoomOut } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { downloadJobImage, getDownloads, getJob, submitGeneration, uploadImage } from "@/lib/api";
import type { JobDetail } from "@/lib/api";
import type { SessionUser } from "@/lib/auth";

type Stroke = { points: number[]; erase: boolean; width: number };
const MAX_BYTES = 10 * 1024 * 1024;

export function EditingStudio({ user, onJob }: { user: SessionUser; onJob: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [source, setSource] = useState("");
  const [natural, setNatural] = useState({ width: 0, height: 0 });
  const [lines, setLines] = useState<Stroke[]>([]);
  const [redo, setRedo] = useState<Stroke[]>([]);
  const [tool, setTool] = useState<"brush" | "eraser">("brush");
  const [brush, setBrush] = useState(30);
  const [zoom, setZoom] = useState(1);
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobDetail | null>(null);
  const [result, setResult] = useState("");
  const [consent, setConsent] = useState(false);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const drawing = useRef(false);
  const width = Math.min(760, natural.width || 760);
  const height = natural.width ? Math.round(width * natural.height / natural.width) : 480;

  function choose(next?: File) {
    if (!next) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(next.type) || next.size > MAX_BYTES) {
      setError("Choose a PNG, JPEG, or WebP image under 10 MiB.");
      return;
    }
    if (source) URL.revokeObjectURL(source);
    setError(""); setFile(next); setSource(URL.createObjectURL(next)); setLines([]); setRedo([]); setResult(""); setJob(null);
  }

  function position(event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) {
    const point = event.target.getStage()?.getPointerPosition();
    return point ? { x: point.x / zoom, y: point.y / zoom } : null;
  }
  function start(event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) {
    if (!file) return;
    event.evt.preventDefault();
    const point = position(event);
    if (!point) return;
    drawing.current = true;
    setLines(old => [...old, { points: [point.x, point.y], erase: tool === "eraser", width: brush }]);
    setRedo([]);
  }
  function move(event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) {
    if (!drawing.current) return;
    event.evt.preventDefault();
    const point = position(event);
    if (!point) return;
    setLines(old => {
      const copy = [...old];
      const last = copy[copy.length - 1];
      copy[copy.length - 1] = { ...last, points: [...last.points, point.x, point.y] };
      return copy;
    });
  }
  function undo() {
    setLines(old => {
      if (!old.length) return old;
      const removed = old[old.length - 1];
      setRedo(stack => [...stack, removed]);
      return old.slice(0, -1);
    });
  }
  function redoStroke() {
    setRedo(old => {
      if (!old.length) return old;
      const restored = old[old.length - 1];
      setLines(strokes => [...strokes, restored]);
      return old.slice(0, -1);
    });
  }

  async function makeEdit() {
    if (!file || !prompt.trim() || !natural.width || !natural.height || !consent) return;
    setBusy(true); setError(""); setResult("");
    try {
      const sourceKey = await uploadImage(file, user.token);
      let maskKey: string | undefined;
      if (lines.length) {
        const mask = document.createElement("canvas");
        mask.width = natural.width; mask.height = natural.height;
        const context = mask.getContext("2d");
        if (!context) throw new Error("Could not prepare the edit mask.");
        context.fillStyle = "black"; context.fillRect(0, 0, mask.width, mask.height);
        const scaleX = natural.width / width; const scaleY = natural.height / height;
        lines.forEach(stroke => {
          context.beginPath(); context.globalCompositeOperation = stroke.erase ? "destination-out" : "source-over";
          context.strokeStyle = "white"; context.lineWidth = stroke.width * (scaleX + scaleY) / 2;
          context.lineCap = "round"; context.lineJoin = "round";
          for (let i = 0; i < stroke.points.length; i += 2) {
            const x = stroke.points[i] * scaleX; const y = stroke.points[i + 1] * scaleY;
            if (i === 0) context.moveTo(x, y); else context.lineTo(x, y);
          }
          context.stroke();
        });
        context.globalCompositeOperation = "source-over";
        const blob = await new Promise<Blob>((resolve, reject) => mask.toBlob(value => value ? resolve(value) : reject(new Error("Could not encode mask.")), "image/png"));
        maskKey = await uploadImage(new File([blob], "mask.png", { type: "image/png" }), user.token);
      }
      const accepted = await submitGeneration({ operation: "image_to_image", model: "flux-2-klein-4b", prompt: prompt.trim(), source_object_key: sourceKey, ...(maskKey ? { mask_object_key: maskKey } : {}), width: natural.width, height: natural.height }, user.token, crypto.randomUUID());
      setJob(accepted); onJob();
      let latest: JobDetail = accepted;
      for (let i = 0; i < 80 && !["SUCCEEDED", "FAILED", "CANCELLED"].includes(latest.status); i++) {
        await new Promise(resolve => window.setTimeout(resolve, 2200));
        latest = await getJob(accepted.job_id, user.token); setJob(latest);
      }
      if (latest.status === "SUCCEEDED") {
        const downloads = await getDownloads(latest.job_id, user.token);
        setResult(downloads.previews?.[0] || downloads.downloads[0] || "");
      } else if (latest.status === "FAILED") setError(latest.error_code || "The edit failed. You can retry with a new submission.");
      else if (latest.status !== "CANCELLED") setError("This job is still processing. Check History for its latest status.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Edit failed. Please retry.");
    } finally { setBusy(false); }
  }

  async function download() { if (!job) return; try { await downloadJobImage(job.job_id, user.token); } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not download image."); } }

  return <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="edit-layout">
    <Card className="edit-canvas-card">
      <div className="canvas-toolbar"><div><span className="eyebrow">02 / REFINE</span><CardTitle>Editing canvas</CardTitle></div><div className="tool-group">
        <button className={tool === "brush" ? "tool-button active" : "tool-button"} onClick={() => setTool("brush")} aria-label="Brush tool"><span className="brush-dot" /></button>
        <button className={tool === "eraser" ? "tool-button active" : "tool-button"} onClick={() => setTool("eraser")} aria-label="Eraser"><Eraser size={16} /></button>
        <button className="tool-button" onClick={undo} disabled={!lines.length} aria-label="Undo"><Undo2 size={16} /></button>
        <button className="tool-button" onClick={redoStroke} disabled={!redo.length} aria-label="Redo"><Redo2 size={16} /></button>
        <button className="tool-button" onClick={() => setZoom(value => Math.max(.5, value - .1))} aria-label="Zoom out"><ZoomOut size={16} /></button>
        <span className="zoom-label">{Math.round(zoom * 100)}%</span>
        <button className="tool-button" onClick={() => setZoom(value => Math.min(2, value + .1))} aria-label="Zoom in"><ZoomIn size={16} /></button>
      </div></div>
      <label className="upload-drop" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files[0]); }}><Upload size={17} /><span>{file ? file.name : "Drop an image here or browse"}</span><input type="file" accept="image/png,image/jpeg,image/webp" onChange={event => choose(event.target.files?.[0])} /></label>
      {file && <div className="konva-wrap"><Stage width={width} height={height} scaleX={zoom} scaleY={zoom} onMouseDown={start} onMousemove={move} onMouseup={() => { drawing.current = false; }} onMouseleave={() => { drawing.current = false; }} onTouchStart={start} onTouchMove={move} onTouchEnd={() => { drawing.current = false; }}><Layer><KonvaImage image={imageRef.current ?? undefined} width={width} height={height} /></Layer><Layer>{lines.map((stroke, index) => <Line key={index} points={stroke.points} stroke="#c4ff4d" strokeWidth={stroke.width} lineCap="round" lineJoin="round" tension={0.25} globalCompositeOperation={stroke.erase ? "destination-out" : "source-over"} />)}</Layer></Stage><img src={source} alt="" className="source-loader" onLoad={event => { imageRef.current = event.currentTarget; setNatural({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight }); }} /></div>}
      {!file && <div className="canvas-empty"><Upload size={28} /><p>Upload an image to begin.</p><small>PNG, JPEG, or WebP · up to 10 MiB</small></div>}
      <div className="canvas-footer"><label>Brush size <input type="range" min="8" max="100" value={brush} onChange={event => setBrush(Number(event.target.value))} /><span>{brush}px</span></label><button className="text-action" onClick={() => { setLines([]); setRedo([]); }}>Clear guide</button></div>
    </Card>
    <Card className="edit-controls"><span className="eyebrow">FLUX.2 KLEIN 4B</span><h2>Describe the change.</h2>
      <p className="muted">Describe the edit. Painting is optional and provides a visual guide; Cloudflare may change areas outside it.</p>
      <label className="field-label" htmlFor="edit-prompt">Edit instruction</label><textarea id="edit-prompt" value={prompt} onChange={event => setPrompt(event.target.value)} maxLength={2000} placeholder="Replace the cloudy sky with a warm sunset…" />
      <label className="consent-row"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} /><span>Allow this image to be sent to Cloudflare for editing.</span></label>
      <Button className="generate-button" disabled={!file || !natural.width || !natural.height || !prompt.trim() || !consent || busy} onClick={() => void makeEdit()}>{busy ? <LoaderCircle className="spin" size={16} /> : <Eye size={16} />} {busy ? `${job?.status || "Uploading"}…` : "Apply edit"}</Button>
      {error && <p className="error-message" role="alert">{error}</p>}
      {result && <div className="compare-block"><span className="eyebrow">BEFORE / AFTER</span><div className="compare-images"><figure><img src={source} alt="Original image" /><figcaption>Original</figcaption></figure><figure><img src={result} alt="Edited image" /><figcaption><button type="button" onClick={() => void download()}>Edited · Download</button></figcaption></figure></div></div>}
    </Card>
  </motion.div>;
}

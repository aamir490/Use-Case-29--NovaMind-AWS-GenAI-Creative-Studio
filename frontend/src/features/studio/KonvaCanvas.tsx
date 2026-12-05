import { Layer, Rect, Stage, Text } from "react-konva";

export function KonvaCanvas({ width = 640, height = 360 }: { width?: number; height?: number }) {
  return <div className="overflow-auto rounded-xl bg-slate-950 p-3" aria-label="Image editing canvas">
    <Stage width={width} height={height} role="img" aria-label="Konva editing canvas preview">
      <Layer>
        <Rect width={width} height={height} fill="#111827" cornerRadius={10} />
        <Rect x={width * 0.27} y={height * 0.2} width={width * 0.46} height={height * 0.6} stroke="#94a3b8" dash={[8, 8]} cornerRadius={8} />
        <Text x={width * 0.34} y={height * 0.47} text="Drop image to edit" fill="#cbd5e1" fontSize={16} />
      </Layer>
    </Stage>
  </div>;
}

import { useContext, useState, type ReactNode } from 'react';
import { CardImages } from './matchup-card-images';

type Preview = { src: string; x: number; y: number };

/** The card image next to the pointer, kept inside the window. */
export function CardPreview({ src, name, x, y }: { src: string; name: string; x: number; y: number }) {
  const left = Math.min(x + 16, window.innerWidth - 260);
  const top = Math.max(8, Math.min(y - 120, window.innerHeight - 350));
  return <img className="card-preview" src={src} alt={name} style={{ left, top }} />;
}

/** A card name that shows the card on hover. */
export default function CardName({ name, children }: { name: string; children?: ReactNode }) {
  const images = useContext(CardImages);
  const [preview, setPreview] = useState<Preview | null>(null);
  const src = images[name];
  if (!src) return <span className="card-name">{children ?? name}</span>;
  const show = (event: React.MouseEvent) => setPreview({ src, x: event.clientX, y: event.clientY });
  return (
    <span className="card-name has-image" onMouseEnter={show} onMouseMove={show} onMouseLeave={() => setPreview(null)}>
      {children ?? name}
      {preview && <CardPreview src={preview.src} name={name} x={preview.x} y={preview.y} />}
    </span>
  );
}

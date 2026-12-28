import { useEffect, useRef } from 'react';
import { createApp, h, shallowRef } from 'vue';
import * as DeepDeckPixi from '@deepdeck/pixi';
import { PIXI_LABELS } from './pixiLabels';

type NumberFieldProps = {
  value: number | string;
  onChange: (value: number | string) => void;
  onConfirm: (value: number) => void;
  /** The sending button's text, `{count}` standing for the number. */
  action: string;
  label?: string;
  minimum?: number;
  maximum?: number;
  /** Why the number sent was refused. */
  error?: string;
  busy?: boolean;
};

/** The table's own number field (DeepDeck Pixi), inside the decision dock. */
export default function PixiNumberField(props: NumberFieldProps) {
  const host = useRef<HTMLDivElement>(null);
  const current = useRef(shallowRef(props));
  useEffect(() => { current.current.value = props; });
  useEffect(() => {
    if (!host.current) return;
    const latest = current.current;
    const app = createApp({ render: () => h(DeepDeckPixi.PixiNumberField, {
      action: latest.value.action,
      busy: latest.value.busy ?? false,
      error: latest.value.error ?? '',
      focused: true,
      label: latest.value.label ?? '',
      labels: PIXI_LABELS,
      maximum: latest.value.maximum ?? null,
      minimum: latest.value.minimum ?? null,
      modelValue: latest.value.value,
      onConfirm: (value: number) => latest.value.onConfirm(value),
      'onUpdate:modelValue': (value: number | string) => latest.value.onChange(value),
      shortcuts: true,
    }) });
    app.mount(host.current);
    return () => app.unmount();
  }, []);
  return <div className="pixi-number-host" ref={host} />;
}

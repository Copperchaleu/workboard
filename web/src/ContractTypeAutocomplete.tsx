import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createApp, h, shallowReactive } from 'vue';
import { ElAutocomplete, type AutocompleteFetchSuggestions } from 'element-plus/es/components/autocomplete/index';
import 'element-plus/es/components/autocomplete/style/css';
import './contract-type-autocomplete.css';

interface Props {
  value: string;
  choices: string[];
  disabled: boolean;
  onChange: (value: string) => void;
}

export default function ContractTypeAutocomplete({ value, choices, disabled, onChange }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [state] = useState(() => shallowReactive({ value, choices, disabled, onChange }));
  useLayoutEffect(() => {
    Object.assign(state, { value, choices, disabled, onChange });
  }, [state, value, choices, disabled, onChange]);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    // Native modal dialogs keep elements outside the dialog inert, including dropdowns.
    const dialog = element.closest('dialog') ?? undefined;
    const suggest: AutocompleteFetchSuggestions = (query, done) => {
      const search = query.trim().normalize('NFC').toLocaleLowerCase();
      done(state.choices
        .filter((choice) => choice.normalize('NFC').toLocaleLowerCase().includes(search))
        .map((choice) => ({ value: choice })));
    };
    const app = createApp({
      render: () => h(ElAutocomplete, {
        modelValue: state.value,
        'onUpdate:modelValue': (next: string | number) => {
          const text = String(next);
          if (text === state.value) return;
          state.value = text;
          state.onChange(text);
        },
        ariaLabel: '合同类型',
        placeholder: '选择或输入合同类型',
        required: true,
        maxlength: 80,
        disabled: state.disabled,
        fetchSuggestions: suggest,
        triggerOnFocus: true,
        debounce: 0,
        clearable: true,
        hideLoading: true,
        appendTo: dialog,
        fitInputWidth: true,
        popperClass: 'contract-type-suggestions',
      }),
    });
    app.mount(element);
    return () => app.unmount();
  }, [state]);

  return <div ref={host} className="contract-type-control" />;
}

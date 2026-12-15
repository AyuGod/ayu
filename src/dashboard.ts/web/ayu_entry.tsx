import React from 'react';
import { createRoot, type Root } from 'react-dom/client';
import App, { type AyuController, type AyuExternalState } from './ayu';

let activeRoot: Root | null = null;
let activeContainer: HTMLElement | null = null;

export function mountAyuOrb(container: HTMLElement): void {
    if (!container) return;
    if (activeRoot && activeContainer === container) {
        return;
    }
    if (activeRoot) {
        unmountAyuOrb();
    }
    container.innerHTML = '';
    activeContainer = container;
    activeRoot = createRoot(container);
    activeRoot.render(React.createElement(App));
}

export function unmountAyuOrb(): void {
    if (activeRoot) {
        try {
            activeRoot.unmount();
        } catch (err) {
            console.warn('[AyuMount] Error unmounting React root:', err);
        }
        activeRoot = null;
    }
    if (activeContainer) {
        activeContainer.innerHTML = '';
        activeContainer = null;
    }
    if (typeof window !== 'undefined') {
        delete window.ayuController;
    }
}

declare global {
    interface Window {
        ayuMount?: {
            mount: (container: HTMLElement) => void;
            unmount: () => void;
        };
        ayuController?: AyuController;
    }
}

export type { AyuController, AyuExternalState };

if (typeof window !== 'undefined') {
    window.ayuMount = {
        mount: mountAyuOrb,
        unmount: unmountAyuOrb,
    };
}


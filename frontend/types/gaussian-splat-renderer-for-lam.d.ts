declare module 'gaussian-splat-renderer-for-lam' {
  export interface GaussianSplatRendererOptions {
    backgroundColor?: string;
    alpha?: number;
    downloadProgress?: (percent: number) => void;
    loadProgress?: (percent: number) => void;
    getChatState?: () => 'Idle' | 'Listening' | 'Responding' | 'Thinking';
    getExpressionData?: () => Record<string, number>;
  }

  export class GaussianSplatRenderer {
    static getInstance(
      container: HTMLElement,
      assetPath: string,
      options?: GaussianSplatRendererOptions
    ): Promise<GaussianSplatRenderer | undefined>;

    viewer?: {
      gaussianSplatCount?: number;
      selfDrivenModeRunning?: boolean;
      splatMesh?: {
        getSplatCount?: () => number;
      };
      renderer?: {
        setPixelRatio?: (dpr: number) => void;
        setSize?: (width: number, height: number, updateStyle?: boolean) => void;
      };
      camera?: {
        aspect?: number;
        updateProjectionMatrix?: () => void;
      };
      render?: () => void;
      dispose?: () => Promise<void> | void;
    };

    render(): void;
    dispose(): void;
  }
}

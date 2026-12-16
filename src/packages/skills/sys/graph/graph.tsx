import React, {
  useState,
  useEffect,
  useRef,
  useMemo,
  useCallback,
} from 'react';
import * as THREE from 'three';
import {
  Folder,
  Search,
  Layers,
  Box,
  Share2,
  Sliders,
  Upload,
  FolderOpen,
  RefreshCw,
  ZoomIn,
  ZoomOut,
  Maximize2,
  Minimize2,
  Code2,
  ArrowUpRight,
  ArrowDownLeft,
  Sparkles,
  Eye,
  Filter,
  AlertTriangle,
  Play,
  Pause,
  Info,
  Terminal,
  Plus,
  X,
  ChevronLeft,
  ChevronRight,
  Activity,
  Palette,
  Network,
  HardDrive,
  Download,
  ExternalLink,
  RotateCw,
  RotateCcw,
  Settings,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
} from 'lucide-react';

// ============================================================================
// 1. TYPE DEFINITIONS & INTERFACES
// ============================================================================

export type FileCategory =
  | 'folder'
  | 'react'
  | 'typescript'
  | 'javascript'
  | 'python'
  | 'style'
  | 'json'
  | 'markdown'
  | 'backend'
  | 'database'
  | 'Tests'
  | 'other';

export interface ExportedSymbol {
  name: string;
  kind: 'function' | 'class' | 'component' | 'interface' | 'type' | 'const' | 'default';
  line: number;
}

export interface ImportedReference {
  sourcePath: string; // Raw import specifier e.g. './utils/math'
  resolvedNodeId?: string; // Resolved target FileNode ID
  symbols: string[]; // Imported functions/classes/types
  isDefault?: boolean;
  isNamespace?: boolean;
}

export interface FileNode {
  id: string; // Normalized relative path from root, e.g., "src/components/Navbar.tsx"
  name: string;
  path: string;
  parentId: string | null;
  isDirectory: boolean;
  extension: string;
  category: FileCategory;
  size: number;
  linesOfCode: number;
  depth: number;
  content: string;
  lastModified?: number;
  exports: ExportedSymbol[];
  imports: ImportedReference[];
  externalImports: string[]; // Third-party / stdlib packages (e.g. numpy, fastapi, react)
  // Simulation coordinates (shared across 2D and 3D with smooth interpolation)
  x: number;
  y: number;
  z: number;
  vx: number;
  vy: number;
  vz: number;
  targetX?: number;
  targetY?: number;
  targetZ?: number;
  fx?: number | null;
  fy?: number | null;
  fz?: number | null;
}

export interface GraphLink {
  id: string;
  source: string; // Node ID
  target: string; // Node ID
  type: 'hierarchy' | 'dependency';
  sharedSymbols: string[]; // Functions, classes, types shared along this dependency link
  isCircular?: boolean;
}

export interface ProjectGraphVisualizerProps {
  /** Optional map of relative file paths to raw file content for build-time / SSR injection */
  initialFiles?: Record<string, string>;
  /** Optional custom root project name */
  initialProjectName?: string;
}

export type ViewDimension = '2d' | '3d';
export type LayoutStrategy = 'force' | 'tree' | 'radial';
export type GroupingMode = 'directory' | 'extension' | 'layer' | 'none';
export type ConnectionMode = 'structure' | 'dependencies' | 'hybrid';

export interface ExtensionColorMap {
  [key: string]: string;
}

// ============================================================================
// 2. DEFAULT EXTENSION COLORS, THEMES & SAMPLE WORKSPACE GENERATOR
// ============================================================================

const DEFAULT_CATEGORY_COLORS: ExtensionColorMap = {
  folder: '#f59e0b',     // Amber
  react: '#38bdf8',      // Sky Blue (.tsx, .jsx)
  typescript: '#6366f1', // Indigo (.ts)
  javascript: '#eab308', // Yellow (.js, .mjs)
  style: '#ec4899',      // Pink (.css, .scss)
  json: '#10b981',       // Emerald (.json, .yaml)
  markdown: '#a855f7',   // Violet (.md, .txt)
  python: '#3b82f6',     // Blue (.py)
  backend: '#f97316',    // Orange (.rs, .go)
  database: '#8b5cf6',   // Purple (.sql, .prisma, .graphql)
  Tests: '#14b8a6',      // Teal (.test.ts, .spec.tsx)
  other: '#64748b',      // Gray
};

const DEFAULT_CUSTOM_PALETTE: ExtensionColorMap = {
  folder: '#f43f5e',     // Rose
  react: '#22d3ee',      // Cyan
  typescript: '#818cf8', // Indigo
  javascript: '#facc15', // Yellow
  style: '#e879f9',      // Fuchsia
  json: '#34d399',       // Emerald
  markdown: '#c084fc',   // Purple
  python: '#60a5fa',     // Blue
  backend: '#fb923c',    // Orange
  database: '#a78bfa',   // Violet
  Tests: '#2dd4bf',      // Teal
  other: '#94a3b8',      // Slate
};

const COLOR_PRESETS: Record<string, ExtensionColorMap> = {
  'Cyberpunk Neon': {
    folder: '#ffb800',
    react: '#00f0ff',
    typescript: '#7b61ff',
    javascript: '#fcee0a',
    style: '#ff007f',
    json: '#00ff9d',
    markdown: '#a855f7',
    python: '#3b82f6',
    backend: '#ff5500',
    database: '#d946ef',
    Tests: '#2dd4bf',
    other: '#718096',
  },
  'Obsidian Constellation': {
    folder: '#8b5cf6',
    react: '#60a5fa',
    typescript: '#818cf8',
    javascript: '#fbbf24',
    style: '#f472b6',
    json: '#34d399',
    markdown: '#a78bfa',
    python: '#38bdf8',
    backend: '#fb923c',
    database: '#c084fc',
    Tests: '#2dd4bf',
    other: '#94a3b8',
  },
  'GitHub Dark': {
    folder: '#e3b341',
    react: '#58a6ff',
    typescript: '#3178c6',
    javascript: '#f1e05a',
    style: '#f778ba',
    json: '#3fb950',
    markdown: '#8b949e',
    python: '#3572A5',
    backend: '#dea584',
    database: '#bc8cff',
    Tests: '#56d364',
    other: '#6e7681',
  },
  'Solarized Matrix': {
    folder: '#b58900',
    react: '#2aa198',
    typescript: '#268bd2',
    javascript: '#859900',
    style: '#d33682',
    json: '#2ecc71',
    markdown: '#93a1a1',
    python: '#6c71c4',
    backend: '#cb4b16',
    database: '#9b59b6',
    Tests: '#1abc9c',
    other: '#586e75',
  },
  'Custom Palette': DEFAULT_CUSTOM_PALETTE,
};

/**
 * Generates a realistic, richly interconnected multi-module architecture for instant testing
 * when the user clicks "Load Sample Architecture" in the onboarding screen or Settings menu.
 */
function createSampleArchitectureFiles(): Record<string, string> {
  return {
    'README.md': `# A.Y.U Cognitive Architecture\nCore documentation and topology hub.\n`,
    'package.json': `{\n  "name": "ayu-cognitive-core",\n  "version": "2.4.0"\n}`,
    'src/index.ts': `import { bootstrapBrain } from './brain/index';\nimport { verifySession } from './auth/session';\nimport { Logger } from './utils/logger';\n\nexport async function main() {\n  Logger.info('Starting system');\n  verifySession('token');\n  return bootstrapBrain();\n}\n`,
    'src/auth/session.ts': `import { hashToken } from '../utils/crypto';\nimport { Logger } from '../utils/logger';\n\nexport function verifySession(token: string) {\n  Logger.info('Verifying token');\n  return hashToken(token);\n}\n`,
    'src/auth/permissions.ts': `import { verifySession } from './session';\n\nexport class PermissionGuard {\n  check(t: string) {\n    return verifySession(t);\n  }\n}\n`,
    'src/brain/index.ts': `import { AwarenessEngine } from './awareness/engine';\nimport { CognitiveRouter } from './cognitive/router';\nimport { MemoryStore } from './memory/store';\n\nexport function bootstrapBrain() {\n  const store = new MemoryStore();\n  const awareness = new AwarenessEngine(store);\n  return new CognitiveRouter(awareness);\n}\n`,
    'src/brain/awareness/README.md': `# Awareness Subsystem\nContextual perception and state tracking.\n`,
    'src/brain/awareness/engine.ts': `import { MemoryStore } from '../memory/store';\nimport { ContextVector } from './context';\nimport { AttentionHead } from '../cognitive/attention';\n\nexport class AwarenessEngine {\n  constructor(private store: MemoryStore) {}\n  computeContext() {\n    return new ContextVector(new AttentionHead());\n  }\n}\n`,
    'src/brain/awareness/context.ts': `import { AttentionHead } from '../cognitive/attention';\nimport { normalizeVector } from '../../utils/math';\n\nexport class ContextVector {\n  constructor(public head: AttentionHead) {}\n  normalize(v: number[]) {\n    return normalizeVector(v);\n  }\n}\n`,
    'src/brain/awareness/sensors.py': `from ..cognitive.arbitration import arbitrate_signal\nfrom ...utils.telemetry import record_metric\n\ndef poll_sensors(payload: dict):\n    record_metric("sensor_poll")\n    return arbitrate_signal(payload)\n`,
    'src/brain/cognitive/router.ts': `import { AwarenessEngine } from '../awareness/engine';\nimport { AttentionHead } from './attention';\nimport { ArbitrationController } from './arbitration';\n\nexport class CognitiveRouter {\n  constructor(private awareness: AwarenessEngine) {}\n  route() {\n    const arb = new ArbitrationController();\n    return arb.evaluate(new AttentionHead());\n  }\n}\n`,
    'src/brain/cognitive/attention.ts': `import { normalizeVector, cosineSimilarity } from '../../utils/math';\nimport { Logger } from '../../utils/logger';\n\nexport class AttentionHead {\n  score(a: number[], b: number[]) {\n    Logger.info('Scoring attention');\n    return cosineSimilarity(normalizeVector(a), normalizeVector(b));\n  }\n}\n`,
    'src/brain/cognitive/arbitration.ts': `import { AttentionHead } from './attention';\nimport { MemoryStore } from '../memory/store';\n\nexport class ArbitrationController {\n  evaluate(head: AttentionHead) {\n    const store = new MemoryStore();\n    return { head, store };\n  }\n}\n`,
    'src/brain/cognitive/planner.py': `from .attention import score_weights\nfrom ..memory.episodic import fetch_episodes\n\nclass SymbolicPlanner:\n    def build_plan(self, goal: str):\n        return fetch_episodes(goal)\n`,
    'src/brain/memory/store.ts': `import { Logger } from '../../utils/logger';\nimport { VectorIndex } from './vectorIndex';\n\nexport class MemoryStore {\n  private idx = new VectorIndex();\n  save(key: string) {\n    Logger.info(key);\n    return this.idx.insert(key);\n  }\n}\n`,
    'src/brain/memory/vectorIndex.ts': `import { cosineSimilarity } from '../../utils/math';\n\nexport class VectorIndex {\n  insert(id: string) {\n    return cosineSimilarity([1, 0], [0, 1]);\n  }\n}\n`,
    'src/brain/memory/episodic.py': `from ...utils.telemetry import record_metric\n\ndef fetch_episodes(query: str):\n    record_metric("episodic_lookup")\n    return [query]\n`,
    'src/components/GraphViewport.tsx': `import React from 'react';\nimport { NodeInspector } from './NodeInspector';\nimport { TopHeader } from './TopHeader';\nimport { useGraphPhysics } from '../hooks/useGraphPhysics';\n\nexport function GraphViewport() {\n  const state = useGraphPhysics();\n  return <div>{ JSON.stringify(state) }</div>;\n}\n`,
    'src/components/NodeInspector.tsx': `import React from 'react';\nimport { formatBytes } from '../utils/format';\n\nexport function NodeInspector() {\n  return <aside>{formatBytes(1024)}</aside>;\n}\n`,
    'src/components/TopHeader.tsx': `import React from 'react';\nimport { SettingsMenu } from './SettingsMenu';\n\nexport function TopHeader() {\n  return <header><SettingsMenu /></header>;\n}\n`,
    'src/components/SettingsMenu.tsx': `import React from 'react';\nimport { Logger } from '../utils/logger';\n\nexport function SettingsMenu() {\n  Logger.info('Rendered settings');\n  return <div>Settings</div>;\n}\n`,
    'src/hooks/useGraphPhysics.ts': `import { normalizeVector } from '../utils/math';\n\nexport function useGraphPhysics() {\n  return normalizeVector([1, 2, 3]);\n}\n`,
    'src/utils/math.ts': `export function normalizeVector(v: number[]): number[] {\n  const mag = Math.hypot(...v) || 1;\n  return v.map((n) => n / mag);\n}\n\nexport function cosineSimilarity(a: number[], b: number[]): number {\n  return a.reduce((acc, val, i) => acc + val * (b[i] || 0), 0);\n}\n`,
    'src/utils/crypto.ts': `import { formatBytes } from './format';\n\nexport function hashToken(raw: string): string {\n  return formatBytes(raw.length);\n}\n`,
    'src/utils/format.ts': `export function formatBytes(bytes: number): string {\n  return \`\${(bytes / 1024).toFixed(2)} KB\`;\n}\n`,
    'src/utils/logger.ts': `import { formatBytes } from './format';\n\nexport const Logger = {\n  info: (msg: string) => console.log(msg, formatBytes(msg.length)),\n};\n`,
    'src/utils/telemetry.py': `def record_metric(event_name: str):\n    return {"event": event_name, "ok": True}\n`,
    'scripts/build_topology.py': `from src.utils.telemetry import record_metric\n\ndef export_graph():\n    return record_metric("build_topology")\n`,
    'scripts/validate_ast.py': `from scripts.build_topology import export_graph\n\ndef run_validation():\n    return export_graph()\n`,
    'playground/experiment_alpha.py': `from src.brain.cognitive.planner import SymbolicPlanner\n\ndef run_experiment():\n    return SymbolicPlanner()\n`,
    'playground/benchmark_vectors.ts': `import { cosineSimilarity } from '../src/utils/math';\n\nexport function runBench() {\n  return cosineSimilarity([1, 2], [2, 3]);\n}\n`,
    'styles/theme.css': `@import './tokens.css';\n.graph-canvas { background: #060913; }\n`,
    'styles/tokens.css': `:root { --accent-cyan: #00f0ff; }\n`,
    'database/schema.sql': `CREATE TABLE nodes (id TEXT PRIMARY KEY, path TEXT NOT NULL);\n`,
    'tests/attention.test.ts': `import { AttentionHead } from '../src/brain/cognitive/attention';\n\nexport function testAttention() {\n  const head = new AttentionHead();\n  return head.score([1, 0], [1, 0]);\n}\n`,
    'tests/router.spec.ts': `import { CognitiveRouter } from '../src/brain/cognitive/router';\nimport { AwarenessEngine } from '../src/brain/awareness/engine';\nimport { MemoryStore } from '../src/brain/memory/store';\n\nexport function testRouter() {\n  return new CognitiveRouter(new AwarenessEngine(new MemoryStore()));\n}\n`,
  };
}

// ============================================================================
// 3. PRODUCTION FILE SYSTEM CONFIGURATION & BINARY GUARDS
// ============================================================================

const IGNORED_DIRECTORIES = new Set([
  'node_modules',
  '.git',
  '.hg',
  '.svn',
  '.next',
  '.nuxt',
  '.svelte-kit',
  'dist',
  'build',
  'out',
  'coverage',
  '.cache',
  '.parcel-cache',
  '.turbo',
  '__pycache__',
  '.pytest_cache',
  '.mypy_cache',
  '.ruff_cache',
  '.tox',
  '.venv',
  'venv',
  'env',
  '.env',
  '.idea',
  '.vscode',
  'target',
  'vendor',
  'Pods',
]);

const BINARY_EXTENSIONS = new Set([
  '.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.bmp', '.tiff',
  '.mp4', '.webm', '.mov', '.mp3', '.wav', '.ogg', '.flac',
  '.zip', '.tar', '.gz', '.tgz', '.rar', '.7z', '.bz2',
  '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
  '.exe', '.dll', '.so', '.dylib', '.bin', '.o', '.a', '.lib',
  '.pyc', '.pyo', '.pyd', '.whl', '.class', '.jar', '.wasm',
  '.ttf', '.otf', '.woff', '.woff2', '.eot', '.sqlite', '.db', '.parquet',
]);

const MAX_READABLE_FILE_SIZE = 2 * 1024 * 1024; // 2MB limit for AST text parsing

function shouldIgnoreEntry(name: string, isDirectory: boolean): boolean {
  if (!name || name === '.' || name === '..') return true;
  if (isDirectory && IGNORED_DIRECTORIES.has(name)) return true;
  if (!isDirectory && (name === '.DS_Store' || name === 'Thumbs.db')) return true;
  return false;
}

function isBinaryFilename(filename: string): boolean {
  const lower = filename.toLowerCase();
  const dotIdx = lower.lastIndexOf('.');
  if (dotIdx === -1) return false;
  return BINARY_EXTENSIONS.has(lower.slice(dotIdx));
}

function extractSourceFromText(rawText: string, extension: string): string {
  if (extension === '.ipynb') {
    try {
      const nb = JSON.parse(rawText);
      if (Array.isArray(nb?.cells)) {
        return nb.cells
          .filter((cell: any) => cell?.cell_type === 'code')
          .map((cell: any) =>
            Array.isArray(cell.source) ? cell.source.join('') : String(cell.source || '')
          )
          .join('\n\n');
      }
    } catch {
      return '';
    }
  }
  return rawText;
}

// ============================================================================
// 4. FILE EXTENSION CATEGORIZER & CODE AST/REGEX DEPENDENCY PARSER
// ============================================================================

function categorizeFile(filename: string, isDirectory: boolean): { extension: string; category: FileCategory } {
  if (isDirectory) return { extension: 'dir', category: 'folder' };

  const lower = filename.toLowerCase();
  if (
    lower.endsWith('.test.ts') ||
    lower.endsWith('.test.tsx') ||
    lower.endsWith('.spec.ts') ||
    lower.endsWith('.spec.tsx') ||
    lower.endsWith('_test.py') ||
    lower.startsWith('test_')
  ) {
    const ext = lower.slice(lower.lastIndexOf('.'));
    return { extension: ext, category: 'Tests' };
  }

  const lastDot = lower.lastIndexOf('.');
  const ext = lastDot !== -1 ? lower.slice(lastDot) : '';

  switch (ext) {
    case '.tsx':
    case '.jsx':
      return { extension: ext, category: 'react' };
    case '.ts':
    case '.mts':
    case '.cts':
    case '.d.ts':
      return { extension: ext, category: 'typescript' };
    case '.js':
    case '.mjs':
    case '.cjs':
      return { extension: ext, category: 'javascript' };
    case '.css':
    case '.scss':
    case '.sass':
    case '.less':
      return { extension: ext, category: 'style' };
    case '.json':
    case '.yaml':
    case '.yml':
    case '.toml':
    case '.ini':
    case '.cfg':
      return { extension: ext, category: 'json' };
    case '.md':
    case '.mdx':
    case '.txt':
    case '.rst':
      return { extension: ext, category: 'markdown' };
    case '.py':
    case '.pyi':
    case '.ipynb':
      return { extension: ext, category: 'python' };
    case '.rs':
    case '.go':
    case '.java':
    case '.c':
    case '.cpp':
    case '.h':
    case '.hpp':
    case '.cs':
    case '.rb':
    case '.php':
      return { extension: ext, category: 'backend' };
    case '.sql':
    case '.prisma':
    case '.graphql':
    case '.gql':
      return { extension: ext, category: 'database' };
    default:
      return { extension: ext || 'file', category: 'other' };
  }
}

/**
 * Production AST & Regex lexical analyzer for Python (.py, .pyi, .ipynb),
 * TypeScript/JavaScript/React, Go, Rust, and CSS/SCSS.
 */
function parseFileASTAndDependencies(rawContent: string, extension: string): {
  exports: ExportedSymbol[];
  imports: ImportedReference[];
} {
  const exports: ExportedSymbol[] = [];
  const imports: ImportedReference[] = [];
  const seenExports = new Set<string>();

  const content = extractSourceFromText(rawContent, extension);
  if (!content) return { exports, imports };

  const addExport = (sym: ExportedSymbol) => {
    const key = `${sym.kind}:${sym.name}`;
    if (!seenExports.has(key)) {
      seenExports.add(key);
      exports.push(sym);
    }
  };

  const lines = content.split('\n');
  const isPy = extension === '.py' || extension === '.pyi' || extension === '.ipynb';

  // --- 1. Parse Exports / Public Definitions ---
  lines.forEach((line, idx) => {
    const lineNum = idx + 1;
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('//') || trimmed.startsWith('#') || trimmed.startsWith('/*')) {
      return;
    }

    if (isPy) {
      const pyDef = line.match(/^(?:async\s+)?def\s+([A-Za-z0-9_]+)\s*\(/);
      if (pyDef && !pyDef[1].startsWith('_')) {
        addExport({ name: pyDef[1], kind: 'function', line: lineNum });
        return;
      }
      const pyClass = line.match(/^class\s+([A-Za-z0-9_]+)/);
      if (pyClass && !pyClass[1].startsWith('_')) {
        addExport({ name: pyClass[1], kind: 'class', line: lineNum });
        return;
      }
      const pyConst = line.match(/^([A-Z][A-Z0-9_]{1,})\s*(?::\s*[^=]+)?=/);
      if (pyConst) {
        addExport({ name: pyConst[1], kind: 'const', line: lineNum });
        return;
      }
      if (/^if\s+__name__\s*==\s*['"]__main__['"]\s*:/.test(trimmed)) {
        addExport({ name: '__main__', kind: 'default', line: lineNum });
      }
      return;
    }

    const fnMatch = trimmed.match(/^export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)/);
    if (fnMatch) {
      const name = fnMatch[1];
      const isComponent = /^[A-Z]/.test(name) && (extension === '.tsx' || extension === '.jsx');
      addExport({ name, kind: isComponent ? 'component' : 'function', line: lineNum });
      return;
    }

    const classMatch = trimmed.match(/^export\s+(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z0-9_$]+)/);
    if (classMatch) {
      addExport({ name: classMatch[1], kind: 'class', line: lineNum });
      return;
    }

    const interfaceMatch = trimmed.match(/^export\s+interface\s+([A-Za-z0-9_$]+)/);
    if (interfaceMatch) {
      addExport({ name: interfaceMatch[1], kind: 'interface', line: lineNum });
      return;
    }

    const typeMatch = trimmed.match(/^export\s+(?:type|enum)\s+([A-Za-z0-9_$]+)/);
    if (typeMatch) {
      addExport({ name: typeMatch[1], kind: 'type', line: lineNum });
      return;
    }

    const constMatch = trimmed.match(/^export\s+(?:const|let|var)\s+([A-Za-z0-9_$]+)/);
    if (constMatch) {
      const name = constMatch[1];
      const isComponent = /^[A-Z]/.test(name) && (extension === '.tsx' || extension === '.jsx');
      addExport({ name, kind: isComponent ? 'component' : 'const', line: lineNum });
      return;
    }

    const defaultMatch = trimmed.match(/^export\s+default\s+([A-Za-z0-9_$]+)?/);
    if (defaultMatch) {
      addExport({ name: defaultMatch[1] || 'default', kind: 'default', line: lineNum });
      return;
    }
  });

  // --- 2. Parse Imports ---
  let match: RegExpExecArray | null;

  if (isPy) {
    const uncommentedPy = content
      .split('\n')
      .map((l) => {
        const hashIdx = l.indexOf('#');
        return hashIdx !== -1 ? l.slice(0, hashIdx) : l;
      })
      .join('\n');

    const pyMultiFromRegex = /^[ \t]*from\s+(\.*[A-Za-z0-9_.]*)\s+import\s*\(([\s\S]*?)\)/gm;
    while ((match = pyMultiFromRegex.exec(uncommentedPy)) !== null) {
      const mod = match[1].trim();
      const syms = match[2]
        .split(',')
        .map((s) => s.trim().split(/\s+as\s+/)[0].trim())
        .filter(Boolean);

      if (mod === '.' || mod === '..' || mod === '...') {
        syms.forEach((sym) => {
          imports.push({ sourcePath: `${mod}${sym}`, symbols: [sym] });
        });
      } else if (mod) {
        imports.push({ sourcePath: mod, symbols: syms.length > 0 ? syms : ['*'] });
      }
    }

    const pySingleFromRegex = /^[ \t]*from\s+(\.*[A-Za-z0-9_.]*)\s+import\s+([^\n(][^\n]*)/gm;
    while ((match = pySingleFromRegex.exec(uncommentedPy)) !== null) {
      const mod = match[1].trim();
      const rawList = match[2].replace(/\\$/, '').trim();
      const syms = rawList
        .split(',')
        .map((s) => s.trim().split(/\s+as\s+/)[0].trim())
        .filter(Boolean);

      if (mod === '.' || mod === '..' || mod === '...') {
        syms.forEach((sym) => {
          imports.push({ sourcePath: `${mod}${sym}`, symbols: [sym] });
        });
      } else if (mod) {
        imports.push({ sourcePath: mod, symbols: syms.length > 0 ? syms : ['*'] });
      }
    }

    const pyImportRegex = /^[ \t]*import\s+([^\n]+)/gm;
    while ((match = pyImportRegex.exec(uncommentedPy)) !== null) {
      const modules = match[1]
        .split(',')
        .map((m) => m.trim().split(/\s+as\s+/)[0].trim())
        .filter(Boolean);
      modules.forEach((modName) => {
        imports.push({
          sourcePath: modName,
          symbols: [modName.split('.').pop() || modName],
          isNamespace: true,
        });
      });
    }

    return { exports, imports };
  }

  const esImportExportRegex = /(?:import|export)\s+(?:type\s+)?([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/g;
  while ((match = esImportExportRegex.exec(content)) !== null) {
    const clause = match[1].trim();
    const sourcePath = match[2].trim();
    const symbols: string[] = [];
    let isDefault = false;
    let isNamespace = false;

    const nsMatch = clause.match(/\*\s*(?:as\s+([A-Za-z0-9_$]+))?/);
    if (nsMatch) {
      isNamespace = true;
      symbols.push(nsMatch[1] ? `* as ${nsMatch[1]}` : '*');
    }

    const namedMatch = clause.match(/\{([\s\S]*?)\}/);
    if (namedMatch) {
      const rawNames = namedMatch[1]
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      rawNames.forEach((token) => {
        const cleaned = token.replace(/^type\s+/, '').split(/\s+as\s+/)[0].trim();
        if (cleaned) symbols.push(cleaned);
      });
    }

    const withoutBraces = clause.replace(/\{[\s\S]*?\}/, '').replace(/,/g, '').trim();
    if (withoutBraces && !withoutBraces.startsWith('*')) {
      isDefault = true;
      symbols.push(withoutBraces);
    }

    imports.push({
      sourcePath,
      symbols: symbols.length > 0 ? symbols : ['default'],
      isDefault,
      isNamespace,
    });
  }

  const dynamicImportRegex = /(?:import|require)\s*\(\s*['"]([^'"]+)['"]\s*\)/g;
  while ((match = dynamicImportRegex.exec(content)) !== null) {
    imports.push({
      sourcePath: match[1].trim(),
      symbols: ['(dynamic/require)'],
    });
  }

  const sideEffectRegex = /^[ \t]*import\s+['"]([^'"]+)['"]/gm;
  while ((match = sideEffectRegex.exec(content)) !== null) {
    imports.push({
      sourcePath: match[1].trim(),
      symbols: ['(side-effect)'],
    });
  }

  if (extension === '.css' || extension === '.scss' || extension === '.less') {
    const cssImportRegex = /@import\s+(?:url\()?['"]([^'"]+)['"]\)?/g;
    while ((match = cssImportRegex.exec(content)) !== null) {
      imports.push({
        sourcePath: match[1].trim(),
        symbols: ['@import'],
      });
    }
  }

  return { exports, imports };
}

/**
 * Resolves relative, root-aliased, src-rooted, or Python package imports against the real project file map.
 */
function resolveImportPath(
  importerPath: string,
  importSpec: string,
  nodeMap: Map<string, FileNode>,
  pyModuleIndex: Map<string, string>
): string | undefined {
  const lowerImporter = importerPath.toLowerCase();
  const isPythonImporter =
    lowerImporter.endsWith('.py') ||
    lowerImporter.endsWith('.pyi') ||
    lowerImporter.endsWith('.ipynb');

  if (isPythonImporter) {
    const importerDirParts = importerPath.split('/');
    importerDirParts.pop();

    const candidateBasePaths: string[] = [];

    if (importSpec.startsWith('.')) {
      const dotMatch = importSpec.match(/^(\.+)(.*)$/);
      const dots = dotMatch ? dotMatch[1].length : 1;
      const remainder = dotMatch ? dotMatch[2].replace(/^\//, '').replace(/\./g, '/') : '';
      const relBase = [...importerDirParts];
      for (let i = 1; i < dots; i++) {
        relBase.pop();
      }
      const joined = [...relBase, ...remainder.split('/').filter(Boolean)].join('/');
      if (joined) candidateBasePaths.push(joined);
    } else {
      const slashSpec = importSpec.replace(/\./g, '/');
      const localJoined = [...importerDirParts, slashSpec].filter(Boolean).join('/');
      candidateBasePaths.push(localJoined);
      candidateBasePaths.push(slashSpec);
      candidateBasePaths.push(`src/${slashSpec}`);
      candidateBasePaths.push(`app/${slashSpec}`);
    }

    const pyEndings = ['', '.py', '.pyi', '.ipynb', '/__init__.py', '.ts', '.tsx', '.js'];
    for (const base of candidateBasePaths) {
      for (const ending of pyEndings) {
        const full = `${base}${ending}`;
        const hit = nodeMap.get(full);
        if (hit && !hit.isDirectory) {
          return hit.id;
        }
      }
    }

    if (!importSpec.startsWith('.')) {
      const normalizedDots = importSpec.replace(/\//g, '.');
      const indexedTarget = pyModuleIndex.get(normalizedDots);
      if (indexedTarget && indexedTarget !== importerPath) {
        return indexedTarget;
      }
    }

    return undefined;
  }

  if (!importSpec.startsWith('.') && !importSpec.startsWith('/') && !importSpec.startsWith('@/') && !importSpec.startsWith('~/')) {
    const directCandidates = [importSpec, `src/${importSpec}`];
    const exts = ['', '.ts', '.tsx', '.js', '.jsx', '/index.ts', '/index.tsx', '/index.js'];
    for (const base of directCandidates) {
      for (const ext of exts) {
        const hit = nodeMap.get(`${base}${ext}`);
        if (hit && !hit.isDirectory) return hit.id;
      }
    }
    return undefined;
  }

  const importerParts = importerPath.split('/');
  importerParts.pop();

  let specParts: string[];
  if (importSpec.startsWith('@/') || importSpec.startsWith('~/')) {
    specParts = ['src', ...importSpec.slice(2).split('/')];
  } else if (importSpec.startsWith('/')) {
    specParts = importSpec.slice(1).split('/');
  } else {
    specParts = [...importerParts, ...importSpec.split('/')];
  }

  const resolvedStack: string[] = [];
  for (const part of specParts) {
    if (!part || part === '.') continue;
    if (part === '..') {
      resolvedStack.pop();
    } else {
      resolvedStack.push(part);
    }
  }

  const baseCandidate = resolvedStack.join('/');
  const candidateExtensions = [
    '',
    '.ts',
    '.tsx',
    '.js',
    '.jsx',
    '.mjs',
    '.cjs',
    '.py',
    '.css',
    '.scss',
    '.json',
    '/index.ts',
    '/index.tsx',
    '/index.js',
    '/index.jsx',
  ];

  for (const ext of candidateExtensions) {
    const fullCandidate = `${baseCandidate}${ext}`;
    const matched = nodeMap.get(fullCandidate);
    if (matched && !matched.isDirectory) {
      return matched.id;
    }
  }
  return undefined;
}

// ============================================================================
// 5. DETERMINISTIC GRAPH BUILDER (GOLDEN-ANGLE PHYLLOTAXIS & FIBONACCI LATTICE)
// ============================================================================

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5)); // ~137.50776 degrees

function buildProjectGraph(
  rawFileMap: Record<string, string>,
  previousNodesMap?: Map<string, FileNode>,
  projectRootLabel = 'project-root'
): {
  nodes: FileNode[];
  links: GraphLink[];
} {
  const sortedPaths = Object.keys(rawFileMap).sort();
  if (sortedPaths.length === 0) {
    return { nodes: [], links: [] };
  }

  const nodeMap = new Map<string, FileNode>();
  const pyModuleIndex = new Map<string, string>();
  const prevRoot = previousNodesMap?.get('root');

  const rootNode: FileNode = {
    id: 'root',
    name: projectRootLabel,
    path: 'root',
    parentId: null,
    isDirectory: true,
    extension: 'dir',
    category: 'folder',
    size: 0,
    linesOfCode: 0,
    depth: 0,
    content: '',
    exports: [],
    imports: [],
    externalImports: [],
    x: prevRoot?.x ?? 0,
    y: prevRoot?.y ?? 0,
    z: prevRoot?.z ?? 0,
    vx: 0,
    vy: 0,
    vz: 0,
  };
  nodeMap.set('root', rootNode);

  let folderIndexCounter = 1;

  sortedPaths.forEach((rawPath, index) => {
    const cleanPath = rawPath.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!cleanPath) return;

    const segments = cleanPath.split('/');
    let currentPath = '';
    let parentId = 'root';

    for (let i = 0; i < segments.length - 1; i++) {
      const seg = segments[i];
      currentPath = currentPath ? `${currentPath}/${seg}` : seg;
      if (!nodeMap.has(currentPath)) {
        const prevFolder = previousNodesMap?.get(currentPath);
        const fIdx = folderIndexCounter++;
        const theta = fIdx * GOLDEN_ANGLE;
        const radius = 85 * Math.sqrt(fIdx) + (i + 1) * 35;

        const safePrevX = prevFolder && Number.isFinite(prevFolder.x) ? prevFolder.x : undefined;
        const safePrevY = prevFolder && Number.isFinite(prevFolder.y) ? prevFolder.y : undefined;
        const safePrevZ = prevFolder && Number.isFinite(prevFolder.z) ? prevFolder.z : undefined;

        nodeMap.set(currentPath, {
          id: currentPath,
          name: seg,
          path: currentPath,
          parentId,
          isDirectory: true,
          extension: 'dir',
          category: 'folder',
          size: 0,
          linesOfCode: 0,
          depth: i + 1,
          content: '',
          exports: [],
          imports: [],
          externalImports: [],
          x: safePrevX ?? Math.cos(theta) * radius,
          y: safePrevY ?? Math.sin(theta) * radius,
          z: safePrevZ ?? Math.sin(fIdx * 1.1) * (60 + i * 40),
          vx: 0,
          vy: 0,
          vz: 0,
        });
      }
      parentId = currentPath;
    }

    const fileName = segments[segments.length - 1];
    const content = rawFileMap[rawPath] ?? '';
    const { extension, category } = categorizeFile(fileName, false);
    const { exports, imports } = parseFileASTAndDependencies(content, extension);
    const loc = content ? content.split('\n').length : 0;
    const size = new Blob([content]).size;

    const prevFile = previousNodesMap?.get(cleanPath);
    const safeFileX = prevFile && Number.isFinite(prevFile.x) ? prevFile.x : undefined;
    const safeFileY = prevFile && Number.isFinite(prevFile.y) ? prevFile.y : undefined;
    const safeFileZ = prevFile && Number.isFinite(prevFile.z) ? prevFile.z : undefined;

    const totalCount = Math.max(1, sortedPaths.length);
    const theta = (index + 1) * GOLDEN_ANGLE;
    const phi = Math.acos(1 - (2 * (index + 0.5)) / totalCount);
    const planarRadius = 56 * Math.sqrt(index + 2);
    const sphereRadius = 140 + segments.length * 42 + Math.sqrt(totalCount) * 10;

    const fileNode: FileNode = {
      id: cleanPath,
      name: fileName,
      path: cleanPath,
      parentId,
      isDirectory: false,
      extension,
      category,
      size,
      linesOfCode: loc,
      depth: segments.length,
      content,
      exports,
      imports,
      externalImports: [],
      x: safeFileX ?? Math.cos(theta) * planarRadius,
      y: safeFileY ?? Math.sin(theta) * planarRadius,
      z: safeFileZ ?? Math.cos(phi) * sphereRadius,
      vx: 0,
      vy: 0,
      vz: 0,
    };

    nodeMap.set(cleanPath, fileNode);

    if (extension === '.py' || extension === '.pyi') {
      const noExt = cleanPath.replace(/\/__init__\.pyi?$/, '').replace(/\.pyi?$/, '');
      const dottedFull = noExt.replace(/\//g, '.');
      pyModuleIndex.set(dottedFull, cleanPath);
      const dottedParts = dottedFull.split('.');
      for (let s = 1; s < dottedParts.length; s++) {
        const suffix = dottedParts.slice(s).join('.');
        if (!pyModuleIndex.has(suffix)) {
          pyModuleIndex.set(suffix, cleanPath);
        }
      }
    }

    let currParent: string | null = parentId;
    while (currParent) {
      const pNode = nodeMap.get(currParent);
      if (pNode) {
        pNode.size += size;
        pNode.linesOfCode += loc;
        currParent = pNode.parentId;
      } else {
        break;
      }
    }
  });

  const links: GraphLink[] = [];
  const dependencyPairSet = new Map<string, GraphLink>();

  nodeMap.forEach((node) => {
    if (node.parentId && nodeMap.has(node.parentId)) {
      links.push({
        id: `hier:${node.parentId}->${node.id}`,
        source: node.parentId,
        target: node.id,
        type: 'hierarchy',
        sharedSymbols: [],
      });
    }

    if (!node.isDirectory && node.imports.length > 0) {
      const externalSet = new Set<string>();
      node.imports.forEach((imp) => {
        const resolvedId = resolveImportPath(node.id, imp.sourcePath, nodeMap, pyModuleIndex);
        imp.resolvedNodeId = resolvedId;
        if (resolvedId && resolvedId !== node.id) {
          const linkId = `dep:${node.id}->${resolvedId}`;
          const existing = dependencyPairSet.get(linkId);
          if (existing) {
            imp.symbols.forEach((sym) => {
              if (!existing.sharedSymbols.includes(sym)) {
                existing.sharedSymbols.push(sym);
              }
            });
          } else {
            const newLink: GraphLink = {
              id: linkId,
              source: node.id,
              target: resolvedId,
              type: 'dependency',
              sharedSymbols: [...imp.symbols],
            };
            dependencyPairSet.set(linkId, newLink);
            links.push(newLink);
          }
        } else if (!imp.sourcePath.startsWith('.')) {
          const pkgRoot = imp.sourcePath.startsWith('@')
            ? imp.sourcePath.split('/').slice(0, 2).join('/')
            : imp.sourcePath.split(/[/.]/)[0];
          if (pkgRoot) externalSet.add(pkgRoot);
        }
      });
      node.externalImports = Array.from(externalSet);
    }
  });

  dependencyPairSet.forEach((link) => {
    const reverseKey = `dep:${link.target}->${link.source}`;
    if (dependencyPairSet.has(reverseKey)) {
      link.isCircular = true;
    }
  });

  return {
    nodes: Array.from(nodeMap.values()),
    links,
  };
}

/**
 * Fast 2D Axis-Aligned Bounding Box (AABB) vs Line Segment visibility check
 * used for frustum-culling off-screen wires during "all-at-once" flow simulation.
 */
function isSegmentInViewport2D(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  minX: number,
  maxX: number,
  minY: number,
  maxY: number
): boolean {
  if (x1 < minX && x2 < minX) return false;
  if (x1 > maxX && x2 > maxX) return false;
  if (y1 < minY && y2 < minY) return false;
  if (y1 > maxY && y2 > maxY) return false;
  return true;
}

function hexToRgbNormalized(hex: string): { r: number; g: number; b: number; rgbString: string } {
  const clean = hex.replace('#', '').trim();
  const full =
    clean.length === 3
      ? clean
        .split('')
        .map((c) => c + c)
        .join('')
      : clean.padEnd(6, '0').slice(0, 6);
  const num = parseInt(full, 16);
  const r255 = (num >> 16) & 255;
  const g255 = (num >> 8) & 255;
  const b255 = num & 255;
  return {
    r: r255 / 255,
    g: g255 / 255,
    b: b255 / 255,
    rgbString: `${r255}, ${g255}, ${b255}`,
  };
}

// ============================================================================
// 6. MAIN REACT COMPONENT
// ============================================================================

const CUSTOM_PALETTE_STORAGE_KEY = 'ayu_custom_palette_preset_v1';
const SAVED_CUSTOM_PRESETS_STORAGE_KEY = 'ayu_saved_custom_presets_v1';

export function ProjectGraphVisualizer({
  initialFiles = () => createSampleArchitectureFiles(),
  initialProjectName = 'A.Y.U-cognitive-core',
}: {
  initialFiles?: Record<string, string> | (() => Record<string, string>);
  initialProjectName?: string;
} = {}) {
  // --- Real File Map State (Pre-loaded with Sample Architecture so Preview is immediately interactive) ---
  const [fileMap, setFileMap] = useState<Record<string, string>>(() =>
    typeof initialFiles === 'function' ? initialFiles() : initialFiles
  );
  const [projectName, setProjectName] = useState<string>(initialProjectName);
  const [isDraggingOverWindow, setIsDraggingOverWindow] = useState<boolean>(false);
  const [liveWatchEnabled, setLiveWatchEnabled] = useState<boolean>(false);
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);

  const rootDirHandleRef = useRef<any | null>(null);
  const fileHandlesMapRef = useRef<Map<string, any>>(new Map());
  const previousNodesRef = useRef<Map<string, FileNode>>(new Map());

  // --- Visualization & Mode State ---
  const [dimension, setDimension] = useState<ViewDimension>('2d');
  const [layoutStrategy, setLayoutStrategy] = useState<LayoutStrategy>('force');
  const [connectionMode, setConnectionMode] = useState<ConnectionMode>('hybrid');
  const [groupingMode, setGroupingMode] = useState<GroupingMode>('directory');
  const [isSimulating, setIsSimulating] = useState<boolean>(true);

  // --- Rotation Simulation State ---
  const [isRotating, setIsRotating] = useState<boolean>(false);
  const [rotationSpeed, setRotationSpeed] = useState<number>(0.8);
  const [rotationDirection, setRotationDirection] = useState<1 | -1>(1);

  // --- Direct Hover Wire Visibility State (Strictly Direct Cursor-On-Node) ---
  const [hideWiresByDefault, setHideWiresByDefault] = useState<boolean>(false);
  const [wireColor, setWireColor] = useState<string>('#64748b');
  const [wireOpacity, setWireOpacity] = useState<number>(0.65);

  // --- All-at-Once Import Flow Simulation State ---
  const [isFlowSimulating, setIsFlowSimulating] = useState<boolean>(true);
  const [flowSpeed, setFlowSpeed] = useState<number>(1.0);
  const [flowLength, setFlowLength] = useState<number>(0.18);
  const [activeFlowWireCount, setActiveFlowWireCount] = useState<number>(0);

  // --- Collapsible Side Panels State ---
  const [isLeftPanelOpen, setIsLeftPanelOpen] = useState<boolean>(true);
  const [isRightPanelOpen, setIsRightPanelOpen] = useState<boolean>(false);

  // --- Consolidated Top-Right PFP Settings Menu State ---
  const [isSettingsMenuOpen, setIsSettingsMenuOpen] = useState<boolean>(false);
  const settingsDropdownRef = useRef<HTMLDivElement | null>(null);

  // --- Customization Engine & Custom Palette Preset State ---
  const [customPalette, setCustomPalette] = useState<ExtensionColorMap>(() => {
    try {
      const saved = window.localStorage.getItem(CUSTOM_PALETTE_STORAGE_KEY);
      if (saved) {
        return { ...DEFAULT_CUSTOM_PALETTE, ...JSON.parse(saved) };
      }
    } catch {
      // ignore storage errors
    }
    return DEFAULT_CUSTOM_PALETTE;
  });

  const [savedCustomPresets, setSavedCustomPresets] = useState<Record<string, ExtensionColorMap>>(() => {
    try {
      const saved = window.localStorage.getItem(SAVED_CUSTOM_PRESETS_STORAGE_KEY);
      if (saved) {
        return JSON.parse(saved);
      }
    } catch {
      // ignore storage errors
    }
    return {};
  });

  const [customPresetNameInput, setCustomPresetNameInput] = useState<string>('');
  const [categoryColors, setCategoryColors] = useState<ExtensionColorMap>(DEFAULT_CATEGORY_COLORS);
  const [activePreset, setActivePreset] = useState<string>('Obsidian Constellation');
  const [showLabels, setShowLabels] = useState<boolean>(true);
  const [showParticles, setShowParticles] = useState<boolean>(true);
  const [glowIntensity, setGlowIntensity] = useState<number>(1.25);

  // Combined Palette Presets (Built-in + Custom Palette + Any User-Saved Custom Presets)
  const allColorPresets = useMemo<Record<string, ExtensionColorMap>>(() => {
    return {
      ...COLOR_PRESETS,
      'Custom Palette': customPalette,
      ...savedCustomPresets,
    };
  }, [customPalette, savedCustomPresets]);

  const handleUpdateCategoryColor = useCallback((cat: FileCategory, hex: string) => {
    setCategoryColors((prev) => {
      const next = { ...prev, [cat]: hex };
      setCustomPalette(next);
      try {
        window.localStorage.setItem(CUSTOM_PALETTE_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // ignore storage errors
      }
      return next;
    });
    setActivePreset('Custom Palette');
  }, []);

  const handleSaveNamedCustomPreset = useCallback(() => {
    const trimmed = customPresetNameInput.trim();
    if (!trimmed) return;
    const nextSaved = {
      ...savedCustomPresets,
      [trimmed]: { ...categoryColors },
    };
    setSavedCustomPresets(nextSaved);
    setActivePreset(trimmed);
    setCustomPresetNameInput('');
    try {
      window.localStorage.setItem(SAVED_CUSTOM_PRESETS_STORAGE_KEY, JSON.stringify(nextSaved));
    } catch {
      // ignore storage errors
    }
  }, [customPresetNameInput, savedCustomPresets, categoryColors]);

  const handleDeleteNamedCustomPreset = useCallback(
    (name: string, e: React.MouseEvent) => {
      e.stopPropagation();
      const nextSaved = { ...savedCustomPresets };
      delete nextSaved[name];
      setSavedCustomPresets(nextSaved);
      if (activePreset === name) {
        setActivePreset('Custom Palette');
        setCategoryColors(customPalette);
      }
      try {
        window.localStorage.setItem(SAVED_CUSTOM_PRESETS_STORAGE_KEY, JSON.stringify(nextSaved));
      } catch {
        // ignore storage errors
      }
    },
    [savedCustomPresets, activePreset, customPalette]
  );

  const handleResetCustomPalette = useCallback(() => {
    setCustomPalette(DEFAULT_CUSTOM_PALETTE);
    setCategoryColors(DEFAULT_CUSTOM_PALETTE);
    setActivePreset('Custom Palette');
    try {
      window.localStorage.setItem(
        CUSTOM_PALETTE_STORAGE_KEY,
        JSON.stringify(DEFAULT_CUSTOM_PALETTE)
      );
    } catch {
      // ignore storage errors
    }
  }, []);

  // --- Search, Filtering & Inspection State ---
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [enabledCategories, setEnabledCategories] = useState<Set<FileCategory>>(
    new Set(Object.keys(DEFAULT_CATEGORY_COLORS) as FileCategory[])
  );
  const [onlyCircular, setOnlyCircular] = useState<boolean>(false);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>('README.md');

  // --- UI Panels & Modals ---
  const [leftTab, setLeftTab] = useState<'explorer' | 'customize' | 'filters'>('explorer');
  const [isCodeModalOpen, setIsCodeModalOpen] = useState<boolean>(false);
  const [isHelpModalOpen, setIsHelpModalOpen] = useState<boolean>(false);
  const [editingFilePath, setEditingFilePath] = useState<string>('');
  const [editingFileContent, setEditingFileContent] = useState<string>('');
  const [newFilePathInput, setNewFilePathInput] = useState<string>('');
  const [fps, setFps] = useState<number>(60);
  const [scanStatus, setScanStatus] = useState<string | null>(null);

  // Smooth per-node hover morph and focus opacity tracking
  const hoverMorphMapRef = useRef<Map<string, number>>(new Map());
  const focusOpacityMapRef = useRef<Map<string, number>>(new Map());

  // Close Settings dropdown when clicking outside or pressing Escape
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (
        isSettingsMenuOpen &&
        settingsDropdownRef.current &&
        !settingsDropdownRef.current.contains(e.target as Node)
      ) {
        setIsSettingsMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setIsSettingsMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isSettingsMenuOpen]);

  // Load Sample Architecture Helper
  const handleLoadSampleArchitecture = useCallback(() => {
    const sample = createSampleArchitectureFiles();
    rootDirHandleRef.current = null;
    fileHandlesMapRef.current.clear();
    previousNodesRef.current.clear();
    setProjectName('A.Y.U-cognitive-core');
    setFileMap(sample);
    setSelectedNodeId('README.md');
    setLastSyncedAt(new Date().toLocaleTimeString());
    setScanStatus('Loaded sample architecture (36 modules & AST links)');
    setTimeout(() => setScanStatus(null), 3000);
  }, []);

  // --- Build Graph Data Memo ---
  const { nodes, links } = useMemo(() => {
    const built = buildProjectGraph(fileMap, previousNodesRef.current, projectName);
    const nextMap = new Map<string, FileNode>();
    built.nodes.forEach((n) => nextMap.set(n.id, n));
    previousNodesRef.current = nextMap;
    return built;
  }, [fileMap, projectName]);

  const nodeById = useMemo(() => {
    const map = new Map<string, FileNode>();
    nodes.forEach((n) => map.set(n.id, n));
    return map;
  }, [nodes]);

  // --- Filtered Nodes & Links ---
  const { visibleNodes, visibleLinks, circularNodeIds } = useMemo(() => {
    const circIds = new Set<string>();
    links.forEach((l) => {
      if (l.isCircular) {
        circIds.add(l.source);
        circIds.add(l.target);
      }
    });

    const q = searchQuery.trim().toLowerCase();
    const filteredNodes = nodes.filter((node) => {
      if (!enabledCategories.has(node.category)) return false;
      if (connectionMode === 'dependencies' && node.isDirectory) return false;
      if (onlyCircular && !circIds.has(node.id)) return false;
      if (!q) return true;

      const matchPath = node.path.toLowerCase().includes(q);
      const matchExport = node.exports.some((e) => e.name.toLowerCase().includes(q));
      const matchImport = node.imports.some((imp) =>
        imp.symbols.some((s) => s.toLowerCase().includes(q))
      );
      return matchPath || matchExport || matchImport;
    });

    const visibleIds = new Set(filteredNodes.map((n) => n.id));

    const filteredLinks = links.filter((link) => {
      if (!visibleIds.has(link.source) || !visibleIds.has(link.target)) return false;
      if (connectionMode === 'structure' && link.type !== 'hierarchy') return false;
      if (connectionMode === 'dependencies' && link.type !== 'dependency') return false;
      return true;
    });

    return {
      visibleNodes: filteredNodes,
      visibleLinks: filteredLinks,
      circularNodeIds: circIds,
    };
  }, [nodes, links, enabledCategories, connectionMode, onlyCircular, searchQuery]);

  // Active Focus Target: Strictly direct node hover (`hoveredNodeId`) or clicked selection (`selectedNodeId`)
  const inspectedNodeId = hoveredNodeId || selectedNodeId;
  const inspectedNode = useMemo(
    () => (inspectedNodeId ? nodeById.get(inspectedNodeId) || null : null),
    [inspectedNodeId, nodeById]
  );

  // --- Compute Connected Neighbor Highlights Strictly When Cursor is Directly on a Node ---
  const hoverFocusSet = useMemo(() => {
    const focusNodeIds = new Set<string>();
    const focusLinkIds = new Set<string>();
    const targetId = hoveredNodeId;
    if (!targetId) return { focusNodeIds, focusLinkIds };

    focusNodeIds.add(targetId);

    const allRelevantLinks =
      dimension === '2d'
        ? links.filter(
          (l) =>
            (l.source === targetId || l.target === targetId) &&
            nodeById.has(l.source) &&
            nodeById.has(l.target)
        )
        : visibleLinks.filter((l) => l.source === targetId || l.target === targetId);

    allRelevantLinks.forEach((link) => {
      if (connectionMode === 'structure' && link.type !== 'hierarchy') return;
      if (connectionMode === 'dependencies' && link.type !== 'dependency' && dimension !== '2d') {
        return;
      }
      focusLinkIds.add(link.id);
      focusNodeIds.add(link.source);
      focusNodeIds.add(link.target);
    });
    return { focusNodeIds, focusLinkIds };
  }, [hoveredNodeId, visibleLinks, links, dimension, nodeById, connectionMode]);

  // Precompute local radial offsets of child files around their parent folder for Obsidian-style coupled folder dragging
  const childLocalOffsetsRef = useRef<Map<string, { dx: number; dy: number; dz: number; dist3D: number }>>(
    new Map()
  );
  const folderShellRadius3DRef = useRef<Map<string, number>>(new Map());
  const globalEnvelopeRadius2DRef = useRef<number>(420);

  const connectionHighlight = useMemo(() => {
    const neighborIds = new Set<string>();
    const activeLinkIds = new Set<string>();
    const outgoingDeps: Array<{ targetNode: FileNode; symbols: string[]; isCircular?: boolean }> = [];
    const incomingDeps: Array<{ sourceNode: FileNode; symbols: string[]; isCircular?: boolean }> = [];
    const childNodes: FileNode[] = [];

    if (!inspectedNodeId) {
      return { neighborIds, activeLinkIds, outgoingDeps, incomingDeps, childNodes };
    }

    neighborIds.add(inspectedNodeId);

    links.forEach((link) => {
      if (link.source === inspectedNodeId || link.target === inspectedNodeId) {
        if (connectionMode === 'structure' && link.type !== 'hierarchy') return;
        if (connectionMode === 'dependencies' && link.type !== 'dependency') return;

        activeLinkIds.add(link.id);
        neighborIds.add(link.source);
        neighborIds.add(link.target);

        if (link.type === 'dependency') {
          if (link.source === inspectedNodeId) {
            const targetNode = nodeById.get(link.target);
            if (targetNode) {
              outgoingDeps.push({
                targetNode,
                symbols: link.sharedSymbols,
                isCircular: link.isCircular,
              });
            }
          } else {
            const sourceNode = nodeById.get(link.source);
            if (sourceNode) {
              incomingDeps.push({
                sourceNode,
                symbols: link.sharedSymbols,
                isCircular: link.isCircular,
              });
            }
          }
        } else if (link.type === 'hierarchy' && link.source === inspectedNodeId) {
          const child = nodeById.get(link.target);
          if (child) childNodes.push(child);
        }
      }
    });

    return { neighborIds, activeLinkIds, outgoingDeps, incomingDeps, childNodes };
  }, [inspectedNodeId, links, nodeById, connectionMode]);

  // ============================================================================
  // 7. PRODUCTION FILE SYSTEM SCANNING, DRAG-AND-DROP & LIVE DISK SYNC
  // ============================================================================

  const scanFromDirectoryHandle = useCallback(async (dirHandle: any, silent = false) => {
    if (!silent) {
      setScanStatus(`Scanning "${dirHandle.name}" recursively...`);
    }
    const scannedFiles: Record<string, string> = {};
    const nextFileHandles = new Map<string, any>();

    async function walkDirectory(handle: any, currentPath: string) {
      for await (const entry of handle.values()) {
        if (shouldIgnoreEntry(entry.name, entry.kind === 'directory')) continue;
        const entryPath = currentPath ? `${currentPath}/${entry.name}` : entry.name;

        if (entry.kind === 'directory') {
          await walkDirectory(entry, entryPath);
        } else if (entry.kind === 'file') {
          if (isBinaryFilename(entry.name)) continue;
          try {
            const file = await entry.getFile();
            nextFileHandles.set(entryPath, entry);
            if (file.size <= MAX_READABLE_FILE_SIZE) {
              const text = await file.text();
              scannedFiles[entryPath] = text;
            } else {
              scannedFiles[entryPath] = `// File exceeds 2MB AST parse threshold (${(
                file.size /
                (1024 * 1024)
              ).toFixed(2)} MB)`;
            }
          } catch {
            // Skip unreadable/locked OS files
          }
        }
      }
    }

    await walkDirectory(dirHandle, '');
    fileHandlesMapRef.current = nextFileHandles;

    const paths = Object.keys(scannedFiles);
    setProjectName(dirHandle.name || 'local-repository');
    setFileMap(scannedFiles);
    setLastSyncedAt(new Date().toLocaleTimeString());
    setSelectedNodeId((prev) => (prev && scannedFiles[prev] !== undefined ? prev : paths[0] || null));

    if (!silent) {
      setScanStatus(`Mounted ${paths.length} real files from "${dirHandle.name}"`);
      setTimeout(() => setScanStatus(null), 3500);
    }
  }, []);

  const handleScanLocalDirectory = async () => {
    try {
      if ('showDirectoryPicker' in window) {
        const dirHandle = await (
          window as unknown as { showDirectoryPicker: (opts?: any) => Promise<any> }
        ).showDirectoryPicker({ mode: 'readwrite' }).catch(() =>
          (window as unknown as { showDirectoryPicker: () => Promise<any> }).showDirectoryPicker()
        );
        rootDirHandleRef.current = dirHandle;
        await scanFromDirectoryHandle(dirHandle, false);
      } else {
        directoryInputRef.current?.click();
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        directoryInputRef.current?.click();
      } else {
        setScanStatus(null);
      }
    }
  };

  useEffect(() => {
    if (!liveWatchEnabled || !rootDirHandleRef.current) return;
    const interval = window.setInterval(() => {
      if (rootDirHandleRef.current) {
        scanFromDirectoryHandle(rootDirHandleRef.current, true);
      }
    }, 4000);
    return () => window.clearInterval(interval);
  }, [liveWatchEnabled, scanFromDirectoryHandle]);

  const directoryInputRef = useRef<HTMLInputElement | null>(null);

  const handleDirectoryInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    setScanStatus('Indexing directory files...');
    const scannedFiles: Record<string, string> = {};
    let detectedRootName = 'project-root';

    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      const relPath = ((file as any).webkitRelativePath || file.name).replace(/\\/g, '/');
      const parts = relPath.split('/').filter(Boolean);

      if (parts.some((seg, idx) => shouldIgnoreEntry(seg, idx < parts.length - 1))) {
        continue;
      }
      if (isBinaryFilename(file.name)) continue;

      if (parts.length > 1) {
        detectedRootName = parts[0];
      }
      const normalizedPath = parts.length > 1 ? parts.slice(1).join('/') : relPath;
      if (file.size <= MAX_READABLE_FILE_SIZE) {
        const text = await file.text();
        scannedFiles[normalizedPath] = text;
      } else {
        scannedFiles[normalizedPath] = '';
      }
    }

    rootDirHandleRef.current = null;
    fileHandlesMapRef.current.clear();

    const fileKeys = Object.keys(scannedFiles);
    if (fileKeys.length > 0) {
      setProjectName(detectedRootName);
      setFileMap(scannedFiles);
      setSelectedNodeId(fileKeys[0]);
      setLastSyncedAt(new Date().toLocaleTimeString());
      setScanStatus(`Mounted ${fileKeys.length} files from "${detectedRootName}"`);
      setTimeout(() => setScanStatus(null), 3500);
    } else {
      setScanStatus('No supported source files found in selected directory.');
      setTimeout(() => setScanStatus(null), 3500);
    }
    e.target.value = '';
  };

  const handleWindowDragOver = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (!isDraggingOverWindow) setIsDraggingOverWindow(true);
  };

  const handleWindowDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.currentTarget.contains(e.relatedTarget as Node)) return;
    setIsDraggingOverWindow(false);
  };

  const handleWindowDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDraggingOverWindow(false);

    const items = e.dataTransfer?.items;
    if (!items || items.length === 0) return;

    setScanStatus('Scanning dropped project directory...');
    const scannedFiles: Record<string, string> = {};
    let rootFolderName = 'dropped-workspace';

    const readEntry = async (entry: any, pathPrefix: string): Promise<void> => {
      if (!entry) return;
      if (shouldIgnoreEntry(entry.name, entry.isDirectory)) return;

      if (entry.isFile) {
        if (isBinaryFilename(entry.name)) return;
        await new Promise<void>((resolve) => {
          entry.file(
            async (file: File) => {
              const relPath = pathPrefix ? `${pathPrefix}/${entry.name}` : entry.name;
              if (file.size <= MAX_READABLE_FILE_SIZE) {
                try {
                  scannedFiles[relPath] = await file.text();
                } catch {
                  scannedFiles[relPath] = '';
                }
              }
              resolve();
            },
            () => resolve()
          );
        });
      } else if (entry.isDirectory) {
        const dirReader = entry.createReader();
        const allEntries: any[] = [];

        const readBatch = async (): Promise<void> => {
          const batch: any[] = await new Promise((resolve) => {
            dirReader.readEntries(
              (results: any[]) => resolve(results || []),
              () => resolve([])
            );
          });
          if (batch.length > 0) {
            allEntries.push(...batch);
            await readBatch();
          }
        };

        await readBatch();
        const nextPrefix = pathPrefix ? `${pathPrefix}/${entry.name}` : entry.name;
        for (const child of allEntries) {
          await readEntry(child, nextPrefix);
        }
      }
    };

    const topEntries: any[] = [];
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      const entry = (item as any).webkitGetAsEntry ? (item as any).webkitGetAsEntry() : null;
      if (entry) topEntries.push(entry);
    }

    if (topEntries.length === 1 && topEntries[0].isDirectory) {
      rootFolderName = topEntries[0].name;
      const dirReader = topEntries[0].createReader();
      const children: any[] = [];
      const readAllRootChildren = async (): Promise<void> => {
        const batch: any[] = await new Promise((resolve) =>
          dirReader.readEntries((res: any[]) => resolve(res || []), () => resolve([]))
        );
        if (batch.length > 0) {
          children.push(...batch);
          await readAllRootChildren();
        }
      };
      await readAllRootChildren();
      for (const child of children) {
        await readEntry(child, '');
      }
    } else {
      for (const entry of topEntries) {
        await readEntry(entry, '');
      }
    }

    const keys = Object.keys(scannedFiles);
    if (keys.length > 0) {
      rootDirHandleRef.current = null;
      fileHandlesMapRef.current.clear();
      setProjectName(rootFolderName);
      setFileMap(scannedFiles);
      setSelectedNodeId(keys[0]);
      setLastSyncedAt(new Date().toLocaleTimeString());
      setScanStatus(`Mounted ${keys.length} files from "${rootFolderName}"`);
      setTimeout(() => setScanStatus(null), 3500);
    } else {
      setScanStatus('No readable source code files found in drop.');
      setTimeout(() => setScanStatus(null), 3500);
    }
  };

  const handleExportGraphReport = (format: 'json' | 'mermaid') => {
    if (nodes.length === 0) return;

    let content = '';
    const filename = `${projectName}-topology.${format === 'json' ? 'json' : 'mmd'}`;
    let mime = 'application/json';

    if (format === 'json') {
      const payload = {
        projectName,
        exportedAt: new Date().toISOString(),
        metrics: {
          totalFiles: nodes.filter((n) => !n.isDirectory).length,
          totalDirectories: nodes.filter((n) => n.isDirectory).length,
          totalDependencyLinks: links.filter((l) => l.type === 'dependency').length,
        },
        nodes: nodes.map((n) => ({
          path: n.path,
          category: n.category,
          linesOfCode: n.linesOfCode,
          sizeBytes: n.size,
          exports: n.exports,
          imports: n.imports,
          externalImports: n.externalImports,
        })),
        links,
      };
      content = JSON.stringify(payload, null, 2);
    } else {
      mime = 'text/plain';
      const depLinks = links.filter((l) => l.type === 'dependency');
      const linesOut = ['graph LR'];
      depLinks.forEach((l) => {
        const sId = l.source.replace(/[^A-Za-z0-9_]/g, '_');
        const tId = l.target.replace(/[^A-Za-z0-9_]/g, '_');
        const label = l.sharedSymbols.slice(0, 3).join(', ');
        linesOut.push(`  ${sId}["${l.source}"] -->|${label || 'imports'}| ${tId}["${l.target}"]`);
      });
      content = linesOut.join('\n');
    }

    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  // ============================================================================
  // 8. HIERARCHICAL PARENT-SURROUNDING & CIRCULAR CONSTELLATION LAYOUT ENGINE
  // ============================================================================

  const computeLayoutTargets = useCallback(() => {
    const extList = Object.keys(DEFAULT_CATEGORY_COLORS);
    const is2D = dimension === '2d';
    const nCount = visibleNodes.length;
    if (nCount === 0) return;

    const degreeMap = new Map<string, number>();
    visibleNodes.forEach((n) => degreeMap.set(n.id, 0));
    visibleLinks.forEach((l) => {
      degreeMap.set(l.source, (degreeMap.get(l.source) || 0) + 1);
      degreeMap.set(l.target, (degreeMap.get(l.target) || 0) + 1);
    });

    const childrenByParent = new Map<string, FileNode[]>();
    const directories: FileNode[] = [];
    visibleNodes.forEach((n) => {
      if (n.isDirectory) directories.push(n);
      const pid = n.parentId || 'root';
      if (n.id !== 'root') {
        const list = childrenByParent.get(pid) || [];
        list.push(n);
        childrenByParent.set(pid, list);
      }
    });

    childrenByParent.forEach((list) => {
      list.sort((a, b) => {
        if (a.isDirectory !== b.isDirectory) return a.isDirectory ? -1 : 1;
        if (a.category !== b.category) return a.category.localeCompare(b.category);
        return a.name.localeCompare(b.name);
      });
    });

    // Build a DFS-ordered directory list so folders belonging to the same subsystem stay contiguous
    const dfsDirectories: FileNode[] = [];
    const visitedDirs = new Set<string>();
    const walkDirTreeDFS = (dirId: string) => {
      if (visitedDirs.has(dirId)) return;
      visitedDirs.add(dirId);
      const dNode = nodeById.get(dirId);
      if (dNode && dNode.isDirectory && directories.includes(dNode)) {
        dfsDirectories.push(dNode);
      }
      const subDirs = (childrenByParent.get(dirId) || []).filter((c) => c.isDirectory);
      subDirs.forEach((sd) => walkDirTreeDFS(sd.id));
    };
    walkDirTreeDFS('root');
    directories.forEach((d) => {
      if (!visitedDirs.has(d.id)) walkDirTreeDFS(d.id);
    });

    const nextLocalOffsets = new Map<string, { dx: number; dy: number; dz: number; dist3D: number }>();
    const nextFolderShellRadius3D = new Map<string, number>();

    // --- A. 2D Production-Grade Obsidian Constellation Layout (Scales to 700+ Files) ---
    if (is2D && layoutStrategy === 'force') {
      if (groupingMode === 'directory' || groupingMode === 'none') {
        interface ClusterGroup {
          id: string;
          hubNode: FileNode | null;
          fileChildren: FileNode[];
          radius: number;
          depth: number;
          parentId: string | null;
          subtreeOrder: number;
          x: number;
          y: number;
        }

        const clusters: ClusterGroup[] = [];
        const assignedNodes = new Set<string>();
        const fileToClusterId = new Map<string, string>();

        const computeDandelionRadius2D = (fileCount: number): number => {
          if (fileCount <= 0) return 22;
          let rem = fileCount;
          let ringIdx = 0;
          let lastRingR = 24;
          while (rem > 0) {
            lastRingR = 24 + ringIdx * 17;
            // Adaptive arc capacity so nodes on a ring never crowd each other
            const cap = Math.max(8, Math.floor((2 * Math.PI * lastRingR) / 13.5));
            rem -= cap;
            ringIdx++;
          }
          return lastRingR + 14;
        };

        dfsDirectories.forEach((dir, orderIdx) => {
          const directFiles = (childrenByParent.get(dir.id) || []).filter(
            (c) => !c.isDirectory
          );
          assignedNodes.add(dir.id);
          fileToClusterId.set(dir.id, dir.id);
          directFiles.forEach((f) => {
            assignedNodes.add(f.id);
            fileToClusterId.set(f.id, dir.id);
          });

          clusters.push({
            id: dir.id,
            hubNode: dir,
            fileChildren: directFiles,
            radius: computeDandelionRadius2D(directFiles.length),
            depth: dir.depth,
            parentId: dir.parentId,
            subtreeOrder: orderIdx,
            x: 0,
            y: 0,
          });
        });

        const unassignedFiles = visibleNodes.filter((n) => !assignedNodes.has(n.id));
        if (unassignedFiles.length > 0) {
          const virtualGroups = new Map<string, FileNode[]>();
          unassignedFiles.forEach((f) => {
            const key = f.parentId || 'root';
            const arr = virtualGroups.get(key) || [];
            arr.push(f);
            virtualGroups.set(key, arr);
          });

          virtualGroups.forEach((groupFiles, key) => {
            groupFiles.sort((a, b) => (degreeMap.get(b.id) || 0) - (degreeMap.get(a.id) || 0));
            const hub = groupFiles[0];
            const satellites = groupFiles.slice(1);
            const cid = `virt:${key}`;
            groupFiles.forEach((f) => fileToClusterId.set(f.id, cid));
            clusters.push({
              id: cid,
              hubNode: hub,
              fileChildren: satellites,
              radius: computeDandelionRadius2D(satellites.length),
              depth: hub.depth,
              parentId: hub.parentId,
              subtreeOrder: clusters.length,
              x: 0,
              y: 0,
            });
          });
        }

        // Build inter-cluster AST import affinity weights so related modules pull together
        const clusterAffinity = new Map<string, Map<string, number>>();
        const addClusterAffinity = (cA: string, cB: string, w: number) => {
          if (cA === cB) return;
          if (!clusterAffinity.has(cA)) clusterAffinity.set(cA, new Map());
          const mapA = clusterAffinity.get(cA)!;
          mapA.set(cB, (mapA.get(cB) || 0) + w);
        };

        visibleLinks.forEach((l) => {
          const cS = fileToClusterId.get(l.source);
          const cT = fileToClusterId.get(l.target);
          if (cS && cT && cS !== cT) {
            const weight = l.type === 'hierarchy' ? 2.2 : 1.0;
            addClusterAffinity(cS, cT, weight);
            addClusterAffinity(cT, cS, weight);
          }
        });

        const totalClusters = clusters.length;
        const totalArea = clusters.reduce(
          (acc, c) => acc + Math.PI * (c.radius + 24) * (c.radius + 24),
          0
        );
        const globalEnvelopeRadius = Math.max(260, Math.sqrt(totalArea / Math.PI) * 1.24);
        globalEnvelopeRadius2DRef.current = globalEnvelopeRadius;

        // Seed clusters using contiguous DFS angular sectors + radial depth stratification
        clusters.forEach((c, idx) => {
          if (idx === 0) {
            c.x = 0;
            c.y = 0;
            return;
          }
          // Contiguous angle by DFS subtree order keeps sibling/child folders in the same angular neighborhood
          const sectorAngle = (c.subtreeOrder / Math.max(1, totalClusters - 1)) * Math.PI * 2;
          const jitterAngle = ((idx % 5) - 2) * 0.06;
          const theta = sectorAngle + jitterAngle;
          const normR = Math.sqrt(idx / Math.max(1, totalClusters));
          const r = normR * (globalEnvelopeRadius - c.radius * 0.55);
          c.x = Math.cos(theta) * r;
          c.y = Math.sin(theta) * r;
        });

        const clusterById = new Map<string, ClusterGroup>();
        clusters.forEach((c) => clusterById.set(c.id, c));

        // Multi-pass Import-Affinity + Circle-Packing Solver (85 iterations)
        for (let iter = 0; iter < 85; iter++) {
          const isFinalPackingPhase = iter >= 65;

          // 1. Hierarchical parent-folder & AST import-affinity attraction (active during first 65 iterations)
          if (!isFinalPackingPhase) {
            for (let i = 1; i < totalClusters; i++) {
              const c = clusters[i];
              if (c.parentId && clusterById.has(c.parentId)) {
                const p = clusterById.get(c.parentId)!;
                const dx = p.x - c.x;
                const dy = p.y - c.y;
                const dist = Math.hypot(dx, dy) || 1;
                const idealDist = p.radius + c.radius + 26;
                if (dist > idealDist) {
                  c.x += (dx / dist) * (dist - idealDist) * 0.09;
                  c.y += (dy / dist) * (dist - idealDist) * 0.09;
                }
              }

              const affinities = clusterAffinity.get(c.id);
              if (affinities) {
                affinities.forEach((weight, targetCid) => {
                  const other = clusterById.get(targetCid);
                  if (!other) return;
                  const dx = other.x - c.x;
                  const dy = other.y - c.y;
                  const dist = Math.hypot(dx, dy) || 1;
                  const minAllowed = c.radius + other.radius + 22;
                  if (dist > minAllowed) {
                    const pull = Math.min(0.045, 0.008 * Math.sqrt(weight));
                    c.x += (dx / dist) * (dist - minAllowed) * pull;
                    c.y += (dy / dist) * (dist - minAllowed) * pull;
                  }
                });
              }
            }
          }

          // 2. Strict non-overlapping cluster-to-cluster circle packing
          for (let i = 0; i < totalClusters; i++) {
            const a = clusters[i];
            for (let j = i + 1; j < totalClusters; j++) {
              const b = clusters[j];
              let dx = a.x - b.x;
              let dy = a.y - b.y;
              let dist = Math.hypot(dx, dy);
              const minSep = a.radius + b.radius + 18;
              if (dist < minSep) {
                if (dist < 0.01) {
                  const ang = (i * 1.9 + j * 2.7) % (Math.PI * 2);
                  dx = Math.cos(ang);
                  dy = Math.sin(ang);
                  dist = 1;
                }
                const push = ((minSep - dist) / dist) * (isFinalPackingPhase ? 0.62 : 0.52);
                if (i !== 0) {
                  a.x += dx * push;
                  a.y += dy * push;
                }
                if (j !== 0) {
                  b.x -= dx * push;
                  b.y -= dy * push;
                }
              }
            }
          }

          // 3. Smooth circular boundary containment (Obsidian global disc)
          for (let i = 1; i < totalClusters; i++) {
            const c = clusters[i];
            const distFromOrigin = Math.hypot(c.x, c.y);
            const maxAllowedR = globalEnvelopeRadius - c.radius * 0.35;
            if (distFromOrigin > maxAllowedR && distFromOrigin > 0) {
              const pullBack = (distFromOrigin - maxAllowedR) * 0.42;
              c.x -= (c.x / distFromOrigin) * pullBack;
              c.y -= (c.y / distFromOrigin) * pullBack;
            }
          }
        }

        // Place each parent hub and arrange its child files in evenly spaced concentric dandelion rings
        clusters.forEach((c) => {
          if (c.hubNode) {
            c.hubNode.targetX = c.x;
            c.hubNode.targetY = c.y;
            c.hubNode.targetZ = 0;
          }

          const children = c.fileChildren;
          const totalChildren = children.length;
          let childIdx = 0;
          let ringIdx = 0;

          while (childIdx < totalChildren) {
            const ringRadius = 24 + ringIdx * 17;
            const ringCapacity = Math.max(8, Math.floor((2 * Math.PI * ringRadius) / 13.5));
            const countInThisRing = Math.min(ringCapacity, totalChildren - childIdx);
            const ringPhaseOffset = ringIdx * (Math.PI / countInThisRing);

            for (let k = 0; k < countInThisRing; k++) {
              const fileNode = children[childIdx + k];
              const theta = ringPhaseOffset + (k / countInThisRing) * Math.PI * 2;
              const offsetX = Math.cos(theta) * ringRadius;
              const offsetY = Math.sin(theta) * ringRadius;
              fileNode.targetX = c.x + offsetX;
              fileNode.targetY = c.y + offsetY;
              fileNode.targetZ = 0;

              nextLocalOffsets.set(fileNode.id, {
                dx: offsetX,
                dy: offsetY,
                dz: 0,
                dist3D: ringRadius,
              });
            }

            childIdx += countInThisRing;
            ringIdx++;
          }
        });

        childLocalOffsetsRef.current = nextLocalOffsets;
        return;
      } else if (groupingMode === 'extension') {
        const activeCategories = Array.from(new Set(visibleNodes.map((n) => n.category)));
        visibleNodes.forEach((node) => {
          if (node.id === 'root') {
            node.targetX = 0;
            node.targetY = 0;
            node.targetZ = 0;
            return;
          }
          const catIdx = Math.max(0, activeCategories.indexOf(node.category));
          const catAngle = (catIdx / Math.max(1, activeCategories.length)) * Math.PI * 2;
          const nodesInCat = visibleNodes.filter((n) => n.category === node.category);
          const localIdx = nodesInCat.indexOf(node);
          const clusterCenterR = 240;
          const cx = Math.cos(catAngle) * clusterCenterR;
          const cy = Math.sin(catAngle) * clusterCenterR;
          const localR = 22 * Math.sqrt(localIdx + 1);
          const localTheta = localIdx * GOLDEN_ANGLE;
          node.targetX = cx + Math.cos(localTheta) * localR;
          node.targetY = cy + Math.sin(localTheta) * localR;
          node.targetZ = 0;
        });
        childLocalOffsetsRef.current = nextLocalOffsets;
        return;
      }
    }

    // --- B. 3D Isotropic Spherical Tree Force Layout (Adaptive Equal-Distance File Shells + Outer Orphan Orbit) ---
    const folderCrossDepCount = new Map<string, number>();
    dfsDirectories.forEach((d) => folderCrossDepCount.set(d.id, 0));

    visibleLinks.forEach((l) => {
      if (l.type === 'dependency') {
        const sNode = nodeById.get(l.source);
        const tNode = nodeById.get(l.target);
        if (sNode && tNode && sNode.parentId !== tNode.parentId) {
          if (sNode.parentId) {
            folderCrossDepCount.set(
              sNode.parentId,
              (folderCrossDepCount.get(sNode.parentId) || 0) + 1
            );
          }
          if (tNode.parentId) {
            folderCrossDepCount.set(
              tNode.parentId,
              (folderCrossDepCount.get(tNode.parentId) || 0) + 1
            );
          }
        }
      }
    });

    // Compute adaptive equal-distance 3D sphere radius for each folder based on its file count
    // Every file in a folder sits at the exact same distance from its folder hub, scaled so large folders never crush!
    dfsDirectories.forEach((dir) => {
      const fCount = (childrenByParent.get(dir.id) || []).filter((c) => !c.isDirectory).length;
      const shellR = fCount === 0 ? 30 : Math.max(46, Math.min(120, 15 * Math.sqrt(fCount)));
      nextFolderShellRadius3D.set(dir.id, shellR);
    });
    folderShellRadius3DRef.current = nextFolderShellRadius3D;

    const folder3DCenters = new Map<string, { x: number; y: number; z: number; radius: number }>();
    folder3DCenters.set('root', {
      x: 0,
      y: 0,
      z: 0,
      radius: nextFolderShellRadius3D.get('root') || 46,
    });

    const nonRootDirs = dfsDirectories.filter((d) => d.id !== 'root');
    const totalDirs3D = Math.max(1, nonRootDirs.length);
    const baseConstellationRadius3D = Math.max(210, 52 * Math.cbrt(nCount) + Math.sqrt(totalDirs3D) * 28);

    // Seed all folders isotropically on a 3D Fibonacci sphere stratified by depth (orphan folders orbit outside)
    nonRootDirs.forEach((dir, idx) => {
      const subDirsCount = (childrenByParent.get(dir.id) || []).filter((c) => c.isDirectory).length;
      const isOrphanFolder =
        (folderCrossDepCount.get(dir.id) || 0) === 0 &&
        subDirsCount === 0 &&
        dir.depth <= 2;

      // Uniform 3D Fibonacci sphere direction
      const phi = Math.acos(1 - (2 * (idx + 0.5)) / totalDirs3D);
      const theta = (idx + 0.5) * GOLDEN_ANGLE;
      const ux = Math.cos(theta) * Math.sin(phi);
      const uy = Math.sin(theta) * Math.sin(phi);
      const uz = Math.cos(phi);

      const depthFactor = Math.min(1.15, 0.48 + dir.depth * 0.22);
      let radialDist = isOrphanFolder
        ? baseConstellationRadius3D * 1.32
        : baseConstellationRadius3D * depthFactor;

      // Blend slightly toward parent folder direction so subfolders form a cohesive 3D tree branch without collapsing into a cone
      let cx = ux * radialDist;
      let cy = uy * radialDist;
      let cz = uz * radialDist;

      if (dir.parentId && dir.parentId !== 'root' && folder3DCenters.has(dir.parentId)) {
        const pCenter = folder3DCenters.get(dir.parentId)!;
        cx = pCenter.x * 0.55 + cx * 0.65;
        cy = pCenter.y * 0.55 + cy * 0.65;
        cz = pCenter.z * 0.55 + cz * 0.65;
      }

      folder3DCenters.set(dir.id, {
        x: cx,
        y: cy,
        z: cz,
        radius: nextFolderShellRadius3D.get(dir.id) || 46,
      });
    });

    // 3D Folder Sphere Relaxation Pass: guarantee folder file-shells never overlap or crush into each other
    const folderEntries3D = Array.from(folder3DCenters.entries());
    for (let iter = 0; iter < 45; iter++) {
      for (let i = 0; i < folderEntries3D.length; i++) {
        const [idA, a] = folderEntries3D[i];
        for (let j = i + 1; j < folderEntries3D.length; j++) {
          const [idB, b] = folderEntries3D[j];
          let dx = a.x - b.x;
          let dy = a.y - b.y;
          let dz = a.z - b.z;
          let dist = Math.hypot(dx, dy, dz) || 0.1;
          const minSep = a.radius + b.radius + 36;
          if (dist < minSep) {
            const push = ((minSep - dist) / dist) * 0.5;
            if (idA !== 'root') {
              a.x += dx * push;
              a.y += dy * push;
              a.z += dz * push;
            }
            if (idB !== 'root') {
              b.x -= dx * push;
              b.y -= dy * push;
              b.z -= dz * push;
            }
          }
        }
      }
    }

    visibleNodes.forEach((node, index) => {
      if (layoutStrategy === 'tree') {
        const siblingsAtDepth = visibleNodes.filter((n) => n.depth === node.depth);
        const idxInRow = siblingsAtDepth.indexOf(node);
        const countAtDepth = Math.max(1, siblingsAtDepth.length);
        const yOffset = (node.depth - 2.2) * 125;

        if (!is2D) {
          const coneRadius = node.depth * 95;
          const angle = (idxInRow / countAtDepth) * Math.PI * 2;
          node.targetX = Math.cos(angle) * coneRadius;
          node.targetY = -yOffset;
          node.targetZ = Math.sin(angle) * coneRadius;
        } else {
          const rowSpread = Math.max(1, siblingsAtDepth.length - 1);
          node.targetX = (idxInRow - rowSpread / 2) * 90;
          node.targetY = yOffset;
          node.targetZ = 0;
        }
      } else if (layoutStrategy === 'radial') {
        const siblingsAtDepth = visibleNodes.filter((n) => n.depth === node.depth);
        const idxInRing = siblingsAtDepth.indexOf(node);
        const ringCount = Math.max(1, siblingsAtDepth.length);
        const ringRadius = node.depth * 115;
        const angle = (idxInRing / ringCount) * Math.PI * 2;

        if (!is2D) {
          const phi = Math.acos(1 - (2 * (idxInRing + 0.5)) / ringCount);
          node.targetX = Math.cos(angle) * Math.sin(phi) * ringRadius;
          node.targetY = Math.sin(angle) * Math.sin(phi) * ringRadius;
          node.targetZ = Math.cos(phi) * ringRadius;
        } else {
          node.targetX = Math.cos(angle) * ringRadius;
          node.targetY = Math.sin(angle) * ringRadius;
          node.targetZ = 0;
        }
      } else {
        if (groupingMode === 'extension') {
          const catIdx = Math.max(0, extList.indexOf(node.category));
          const catCount = extList.length;
          const angle = (catIdx / catCount) * Math.PI * 2;
          const zBand = ((catIdx % 5) - 2) * 120;
          const localTheta = index * GOLDEN_ANGLE;
          node.targetX = Math.cos(angle) * 240 + Math.cos(localTheta) * 45;
          node.targetY = Math.sin(angle) * 240 + Math.sin(localTheta) * 45;
          node.targetZ = is2D ? 0 : zBand;
        } else if (groupingMode === 'layer') {
          const layerY =
            node.isDirectory
              ? 220
              : node.path.includes('components')
                ? 90
                : node.path.includes('hooks') || node.path.includes('context')
                  ? -20
                  : node.path.includes('core') || node.path.includes('brain')
                    ? -130
                    : -230;
          const ringAng = index * GOLDEN_ANGLE;
          const layerRadius = 95 + (index % 8) * 26;
          node.targetX = Math.cos(ringAng) * layerRadius;
          node.targetY = layerY;
          node.targetZ = is2D ? 0 : Math.sin(ringAng) * layerRadius;
        } else {
          // 3D Force Mode: Isotropic Spherical Tree with Equal-Distance File Shells around Each Folder
          const parentFolderId = node.isDirectory ? node.id : node.parentId || 'root';
          const center = folder3DCenters.get(parentFolderId) || {
            x: 0,
            y: 0,
            z: 0,
            radius: 48,
          };

          if (node.isDirectory) {
            node.targetX = center.x;
            node.targetY = center.y;
            node.targetZ = is2D ? 0 : center.z;
          } else {
            const fileSiblings = (childrenByParent.get(parentFolderId) || [node]).filter(
              (s) => !s.isDirectory
            );
            const sibIdx = Math.max(0, fileSiblings.indexOf(node));
            const sibCount = Math.max(1, fileSiblings.length);
            const localTheta = (sibIdx + 0.5) * GOLDEN_ANGLE;
            const localPhi = Math.acos(1 - (2 * (sibIdx + 0.5)) / sibCount);

            const equalSpokeRadius = center.radius;
            const dx = Math.cos(localTheta) * Math.sin(localPhi) * equalSpokeRadius;
            const dy = Math.sin(localTheta) * Math.sin(localPhi) * equalSpokeRadius;
            const dz = is2D ? 0 : Math.cos(localPhi) * equalSpokeRadius;

            node.targetX = center.x + dx;
            node.targetY = center.y + dy;
            node.targetZ = center.z + dz;

            nextLocalOffsets.set(node.id, {
              dx,
              dy,
              dz,
              dist3D: equalSpokeRadius,
            });
          }
        }
      }
    });

    childLocalOffsetsRef.current = nextLocalOffsets;
  }, [visibleNodes, visibleLinks, layoutStrategy, groupingMode, dimension, nodeById]);

  useEffect(() => {
    computeLayoutTargets();
  }, [computeLayoutTargets]);

  useEffect(() => {
    if (dimension === '3d' && visibleNodes.length > 0) {
      let maxAbsZ = 0;
      for (let i = 0; i < visibleNodes.length; i++) {
        maxAbsZ = Math.max(maxAbsZ, Math.abs(visibleNodes[i].z || 0));
      }
      if (maxAbsZ < 25) {
        visibleNodes.forEach((n) => {
          if (n.targetX !== undefined && n.targetY !== undefined && n.targetZ !== undefined) {
            n.x = n.targetX;
            n.y = n.targetY;
            n.z = n.targetZ;
          }
        });
      }
    }
  }, [dimension, visibleNodes]);

  /**
   * Physics & Rotation Stepper:
   * - In 2D Force mode: Obsidian-style coupled parent-child dandelion physics where dragging a folder
   *   dynamically pulls all files in that folder along with it and self-adjusts them in a circle around the folder,
   *   while keeping the global graph balanced in a circular disc.
   * - In 3D Force mode: Spherical Tree structure where files maintain an equal radial distance around their parent folder.
   */
  const stepPhysics = useCallback(() => {
    const nCount = visibleNodes.length;
    if (nCount === 0) return;
    const is3D = dimension === '3d';
    const dragged2D = drag2DStateRef.current.draggedNode;

    for (let i = 0; i < nCount; i++) {
      const n = visibleNodes[i];
      if (!Number.isFinite(n.x) || !Number.isFinite(n.y) || !Number.isFinite(n.z)) {
        const angle = i * GOLDEN_ANGLE;
        const r = 60 * Math.sqrt(i + 1);
        n.x = Math.cos(angle) * r;
        n.y = Math.sin(angle) * r;
        n.z = ((i % 5) - 2) * 45;
        n.vx = 0;
        n.vy = 0;
        n.vz = 0;
      }
    }

    if (!is3D && isRotating && rotationSpeed > 0 && !hoveredNodeId && !dragged2D) {
      const deltaAngle = 0.0022 * rotationSpeed * rotationDirection;
      const cosA = Math.cos(deltaAngle);
      const sinA = Math.sin(deltaAngle);

      for (let i = 0; i < nCount; i++) {
        const n = visibleNodes[i];
        if (n.id === 'root') continue;

        if (n.targetX !== undefined && n.targetY !== undefined) {
          const rtx = n.targetX * cosA - n.targetY * sinA;
          const rty = n.targetX * sinA + n.targetY * cosA;
          n.targetX = rtx;
          n.targetY = rty;
        }
        const rx = n.x * cosA - n.y * sinA;
        const ry = n.x * sinA + n.y * cosA;
        n.x = rx;
        n.y = ry;
      }
    }

    if (!isSimulating && !dragged2D) return;

    // --- 1. 2D OBSIDIAN FORCE & COUPLED FOLDER-CIRCLE DYNAMICS (CRITICALLY DAMPED, ZERO JITTER) ---
    if (!is3D && layoutStrategy === 'force') {
      const localOffsets = childLocalOffsetsRef.current;
      const folderNodes = visibleNodes.filter((n) => n.isDirectory);

      // If user is actively dragging a folder, smoothly push overlapping folders' targets aside
      if (dragged2D && dragged2D.isDirectory) {
        for (let i = 0; i < folderNodes.length; i++) {
          const otherF = folderNodes[i];
          if (otherF.id === dragged2D.id || otherF.id === 'root') continue;
          const dx = otherF.x - dragged2D.x;
          const dy = otherF.y - dragged2D.y;
          const dist = Math.hypot(dx, dy) || 0.1;
          const minSep = 78;
          if (dist < minSep) {
            const push = (minSep - dist) * 0.35;
            const nx = otherF.x + (dx / dist) * push;
            const ny = otherF.y + (dy / dist) * push;
            otherF.targetX = nx;
            otherF.targetY = ny;
          }
        }
      }

      // A) Update folder/directory positions with critically damped convergence (no oscillation)
      for (let i = 0; i < folderNodes.length; i++) {
        const fA = folderNodes[i];
        if (fA.fx != null && fA.fy != null) {
          fA.x = fA.fx;
          fA.y = fA.fy;
          fA.z = 0;
          fA.vx = 0;
          fA.vy = 0;
          continue;
        }

        const tx = fA.targetX ?? fA.x;
        const ty = fA.targetY ?? fA.y;
        const dx = tx - fA.x;
        const dy = ty - fA.y;

        if (Math.hypot(dx, dy) < 0.05) {
          fA.x = tx;
          fA.y = ty;
          fA.vx = 0;
          fA.vy = 0;
        } else {
          fA.x += dx * 0.22;
          fA.y += dy * 0.22;
          fA.vx = 0;
          fA.vy = 0;
        }
        fA.z = 0;
      }

      // B) Update leaf file nodes: smoothly trail parent folder and lock into a stable circular ring
      for (let i = 0; i < nCount; i++) {
        const n = visibleNodes[i];
        if (n.isDirectory) continue;

        if (n.fx != null && n.fy != null) {
          n.x = n.fx;
          n.y = n.fy;
          n.z = 0;
          n.vx = 0;
          n.vy = 0;
          continue;
        }

        const parentFolder = n.parentId ? nodeById.get(n.parentId) : null;
        const offset = localOffsets.get(n.id);

        let desiredX = n.targetX ?? n.x;
        let desiredY = n.targetY ?? n.y;

        if (parentFolder && offset && (groupingMode === 'directory' || groupingMode === 'none')) {
          desiredX = parentFolder.x + offset.dx;
          desiredY = parentFolder.y + offset.dy;
          n.targetX = desiredX;
          n.targetY = desiredY;
        }

        const dx = desiredX - n.x;
        const dy = desiredY - n.y;

        if (Math.hypot(dx, dy) < 0.05) {
          n.x = desiredX;
          n.y = desiredY;
          n.vx = 0;
          n.vy = 0;
        } else {
          const lerpFactor =
            dragged2D &&
              (dragged2D.id === n.parentId ||
                (dragged2D.isDirectory && n.path.startsWith(dragged2D.path + '/')))
              ? 0.28
              : 0.22;
          n.x += dx * lerpFactor;
          n.y += dy * lerpFactor;
          n.vx = 0;
          n.vy = 0;
        }
        n.z = 0;
      }
      return;
    }

    // --- 2. TREE OR RADIAL STRUCTURED CONVERGENCE ---
    if (layoutStrategy === 'tree' || layoutStrategy === 'radial') {
      for (let i = 0; i < nCount; i++) {
        const n = visibleNodes[i];
        if (n.fx != null && n.fy != null) {
          n.x = n.fx;
          n.y = n.fy;
          if (n.fz != null) n.z = n.fz;
          continue;
        }
        const tx = n.targetX ?? 0;
        const ty = n.targetY ?? 0;
        const tz = is3D ? (n.targetZ ?? 0) : 0;
        n.x += (tx - n.x) * 0.16;
        n.y += (ty - n.y) * 0.16;
        n.z += (tz - n.z) * 0.16;
      }
      return;
    }

    // --- 3. 3D FORCE MODE: SPHERICAL TREE + EQUAL DISTANCE FILE SHELLS AROUND FOLDERS ---
    const damping = 0.72;
    const localOffsets = childLocalOffsetsRef.current;
    const folderRadii = folderShellRadius3DRef.current;

    // A) Step 3D Folder Nodes first (tree hierarchy target convergence + non-overlapping shell repulsion)
    const folderNodes3D = visibleNodes.filter((n) => n.isDirectory);
    for (let i = 0; i < folderNodes3D.length; i++) {
      const f = folderNodes3D[i];
      if (f.id === 'root') {
        f.x *= 0.82;
        f.y *= 0.82;
        f.z *= 0.82;
        continue;
      }

      const tx = f.targetX ?? 0;
      const ty = f.targetY ?? 0;
      const tz = f.targetZ ?? 0;

      f.vx += (tx - f.x) * 0.065;
      f.vy += (ty - f.y) * 0.065;
      f.vz += (tz - f.z) * 0.065;

      const radA = folderRadii.get(f.id) || 46;
      for (let j = i + 1; j < folderNodes3D.length; j++) {
        const fB = folderNodes3D[j];
        const radB = folderRadii.get(fB.id) || 46;
        const minSep = radA + radB + 32;
        const dx = f.x - fB.x || 0.05;
        const dy = f.y - fB.y || 0.05;
        const dz = f.z - fB.z || 0.05;
        const dist = Math.hypot(dx, dy, dz) || 1;
        if (dist < minSep) {
          const push = ((minSep - dist) / dist) * 0.18;
          f.vx += dx * push;
          f.vy += dy * push;
          f.vz += dz * push;
          fB.vx -= dx * push;
          fB.vy -= dy * push;
          fB.vz -= dz * push;
        }
      }

      f.vx *= damping;
      f.vy *= damping;
      f.vz *= damping;
      f.x += f.vx;
      f.y += f.vy;
      f.z += f.vz;
    }

    // B) Step 3D File Nodes: enforce equal distance on the adaptive spherical shell around their parent folder
    for (let i = 0; i < nCount; i++) {
      const n = visibleNodes[i];
      if (n.isDirectory) continue;

      const parentFolder = n.parentId ? nodeById.get(n.parentId) : null;
      const offset = localOffsets.get(n.id);

      if (parentFolder && offset && (groupingMode === 'directory' || groupingMode === 'none')) {
        const desiredX = parentFolder.x + offset.dx;
        const desiredY = parentFolder.y + offset.dy;
        const desiredZ = parentFolder.z + offset.dz;

        n.vx += (desiredX - n.x) * 0.15;
        n.vy += (desiredY - n.y) * 0.15;
        n.vz += (desiredZ - n.z) * 0.15;

        n.vx *= damping;
        n.vy *= damping;
        n.vz *= damping;

        n.x += n.vx;
        n.y += n.vy;
        n.z += n.vz;

        // Project onto the exact equal-distance sphere around the parent folder node
        const rx = n.x - parentFolder.x;
        const ry = n.y - parentFolder.y;
        const rz = n.z - parentFolder.z;
        const rLen = Math.hypot(rx, ry, rz) || 1;
        const targetDist = offset.dist3D || 48;
        const blendedDist = rLen + (targetDist - rLen) * 0.42;
        n.x = parentFolder.x + (rx / rLen) * blendedDist;
        n.y = parentFolder.y + (ry / rLen) * blendedDist;
        n.z = parentFolder.z + (rz / rLen) * blendedDist;
      } else {
        const tx = n.targetX ?? 0;
        const ty = n.targetY ?? 0;
        const tz = n.targetZ ?? 0;
        n.vx = (n.vx + (tx - n.x) * 0.08) * damping;
        n.vy = (n.vy + (ty - n.y) * 0.08) * damping;
        n.vz = (n.vz + (tz - n.z) * 0.08) * damping;
        n.x += n.vx;
        n.y += n.vy;
        n.z += n.vz;
      }
    }
  }, [
    isSimulating,
    isRotating,
    rotationSpeed,
    rotationDirection,
    hoveredNodeId,
    visibleNodes,
    layoutStrategy,
    groupingMode,
    dimension,
    nodeById,
  ]);

  // ============================================================================
  // 9. 2D INTERACTIVE CANVAS RENDERER (EXACT CURSOR-ON-NODE FOCUS & NEON LINEAR FLOW)
  // ============================================================================

  const canvas2DRef = useRef<HTMLCanvasElement | null>(null);
  const camera2DRef = useRef({ x: 0, y: 0, zoom: 0.95 });
  const drag2DStateRef = useRef<{
    isPanning: boolean;
    draggedNode: FileNode | null;
    lastX: number;
    lastY: number;
  }>({
    isPanning: false,
    draggedNode: null,
    lastX: 0,
    lastY: 0,
  });

  useEffect(() => {
    if (dimension !== '2d') return;
    const canvas = canvas2DRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let animationFrameId: number;
    let flowPhase = 0;
    let lastTime = performance.now();
    let frameCounter = 0;

    const render2D = (now: number) => {
      frameCounter++;
      const shouldUpdateHud = now - lastTime >= 500;
      if (shouldUpdateHud) {
        setFps(Math.min(60, Math.round((frameCounter * 1000) / (now - lastTime))));
        frameCounter = 0;
        lastTime = now;
      }

      flowPhase = (flowPhase + 0.0085 * flowSpeed) % 1;
      stepPhysics();

      const parent = canvas.parentElement;
      if (parent && (canvas.width !== parent.clientWidth || canvas.height !== parent.clientHeight)) {
        canvas.width = parent.clientWidth;
        canvas.height = parent.clientHeight;
      }

      const width = canvas.width;
      const height = canvas.height;
      const { x: camX, y: camY, zoom } = camera2DRef.current;

      const viewMargin = 40 / zoom;
      const viewMinX = (-width / 2 - camX) / zoom - viewMargin;
      const viewMaxX = (width / 2 - camX) / zoom + viewMargin;
      const viewMinY = (-height / 2 - camY) / zoom - viewMargin;
      const viewMaxY = (height / 2 - camY) / zoom + viewMargin;

      // Clear background
      ctx.fillStyle = '#070b14';
      ctx.fillRect(0, 0, width, height);

      ctx.save();
      ctx.translate(width / 2 + camX, height / 2 + camY);
      ctx.scale(zoom, zoom);

      const activeFocusId = hoveredNodeId;
      const hasDirectHoverFocus = Boolean(activeFocusId);
      const { focusNodeIds, focusLinkIds } = hoverFocusSet;
      const { neighborIds } = connectionHighlight;
      const parsedWireColor = hexToRgbNormalized(wireColor);

      const linksToRender2D =
        connectionMode === 'dependencies'
          ? [
            ...links.filter(
              (l) =>
                l.type === 'hierarchy' &&
                nodeById.has(l.source) &&
                nodeById.has(l.target)
            ),
            ...visibleLinks,
          ]
          : visibleLinks;

      const inScreenFlowLinks: Array<{
        sx: number;
        sy: number;
        tx: number;
        ty: number;
        isFocused: boolean;
        isDependency: boolean;
        phaseOffset: number;
      }> = [];

      // --- 1. Draw Connecting Wires ---
      linksToRender2D.forEach((link, linkIdx) => {
        const source = nodeById.get(link.source);
        const target = nodeById.get(link.target);
        if (!source || !target) return;

        if (
          !isSegmentInViewport2D(
            source.x,
            source.y,
            target.x,
            target.y,
            viewMinX,
            viewMaxX,
            viewMinY,
            viewMaxY
          )
        ) {
          return;
        }

        const isDirectFocusLink = hasDirectHoverFocus
          ? focusLinkIds.has(link.id) ||
          link.source === activeFocusId ||
          link.target === activeFocusId
          : false;

        if (hideWiresByDefault && !isDirectFocusLink) {
          return;
        }

        const isDependency = link.type === 'dependency';

        ctx.save();
        ctx.beginPath();

        if (isDirectFocusLink) {
          const glowColor = link.isCircular ? '#ef4444' : '#8b5cf6';
          ctx.globalAlpha = 0.96;
          ctx.strokeStyle = glowColor;
          ctx.lineWidth = (isDependency ? 1.65 : 1.35) / Math.sqrt(zoom);
        } else {
          const alpha = hasDirectHoverFocus ? 0.06 : wireOpacity;
          ctx.strokeStyle = link.isCircular
            ? `rgba(239, 68, 68, ${alpha})`
            : `rgba(${parsedWireColor.rgbString}, ${alpha})`;
          ctx.lineWidth = (isDependency ? 1.05 : 0.95) / Math.sqrt(zoom);
        }

        ctx.moveTo(source.x, source.y);
        ctx.lineTo(target.x, target.y);
        ctx.stroke();
        ctx.restore();

        // Continuous Neon Wire Flow: keep flow active on all visible import/focused wires without turning off on hover
        if (isFlowSimulating && showParticles) {
          if (isDependency || connectionMode === 'structure' || isDirectFocusLink) {
            inScreenFlowLinks.push({
              sx: source.x,
              sy: source.y,
              tx: target.x,
              ty: target.y,
              isFocused: isDirectFocusLink,
              isDependency,
              phaseOffset: (linkIdx * 0.17) % 1,
            });
          }
        }
      });

      if (shouldUpdateHud) {
        setActiveFlowWireCount(inScreenFlowLinks.length);
      }

      // --- 2. Batched Linear NEON Laser Wire Flow (Continuous Wrap-Around, Zero Blinking) ---
      if (isFlowSimulating && showParticles && inScreenFlowLinks.length > 0) {
        const streakFraction = Math.max(0.03, Math.min(0.85, flowLength));

        const traceNeonStreak2D = (
          x0: number,
          y0: number,
          dx: number,
          dy: number,
          tHead: number,
          lenFrac: number
        ) => {
          const tTail = tHead - lenFrac;
          if (tTail >= 0) {
            ctx.moveTo(x0 + dx * tTail, y0 + dy * tTail);
            ctx.lineTo(x0 + dx * tHead, y0 + dy * tHead);
          } else {
            // Seamless wrap-around across 1.0 -> 0.0 boundary so streaks never blink off
            const wrapTail = 1 + tTail;
            if (wrapTail < 0.998) {
              ctx.moveTo(x0 + dx * wrapTail, y0 + dy * wrapTail);
              ctx.lineTo(x0 + dx, y0 + dy);
            }
            if (tHead > 0.002) {
              ctx.moveTo(x0, y0);
              ctx.lineTo(x0 + dx * tHead, y0 + dy * tHead);
            }
          }
        };

        // Pass A: Unfocused visible wires — Outer Neon Cyan Bloom + Inner Laser Core
        ctx.save();
        ctx.lineCap = 'round';
        ctx.strokeStyle = hasDirectHoverFocus
          ? 'rgba(0, 240, 255, 0.16)'
          : 'rgba(0, 240, 255, 0.44)';
        ctx.lineWidth = 3.2 / Math.sqrt(zoom);
        ctx.shadowColor = '#00f0ff';
        ctx.shadowBlur = (hasDirectHoverFocus ? 4 : 8) * glowIntensity;
        ctx.beginPath();
        for (let i = 0; i < inScreenFlowLinks.length; i++) {
          const item = inScreenFlowLinks[i];
          if (item.isFocused) continue;
          const dx = item.sx - item.tx;
          const dy = item.sy - item.ty;
          for (let p = 0; p < 2; p++) {
            const tHead = (flowPhase + item.phaseOffset + p * 0.5) % 1;
            traceNeonStreak2D(item.tx, item.ty, dx, dy, tHead, streakFraction);
          }
        }
        ctx.stroke();

        // Inner bright neon core
        ctx.shadowBlur = 0;
        ctx.strokeStyle = hasDirectHoverFocus ? 'rgba(165, 243, 252, 0.35)' : '#a5f3fc';
        ctx.lineWidth = 1.4 / Math.sqrt(zoom);
        ctx.stroke();
        ctx.restore();

        // Pass B: Focused / Hovered wires — Outer Neon Violet-Magenta Bloom + White-Violet Core
        ctx.save();
        ctx.lineCap = 'round';
        ctx.strokeStyle = 'rgba(217, 70, 239, 0.65)';
        ctx.lineWidth = 4.2 / Math.sqrt(zoom);
        ctx.shadowColor = '#d946ef';
        ctx.shadowBlur = 12 * glowIntensity;
        ctx.beginPath();
        for (let i = 0; i < inScreenFlowLinks.length; i++) {
          const item = inScreenFlowLinks[i];
          if (!item.isFocused) continue;
          const dx = item.tx - item.sx;
          const dy = item.ty - item.sy;
          const focusedLen = Math.min(0.9, streakFraction * 1.2);
          for (let p = 0; p < 2; p++) {
            const tHead = (flowPhase + item.phaseOffset + p * 0.5) % 1;
            traceNeonStreak2D(item.sx, item.sy, dx, dy, tHead, focusedLen);
          }
        }
        ctx.stroke();

        ctx.shadowBlur = 0;
        ctx.strokeStyle = '#f5d0fe';
        ctx.lineWidth = 1.75 / Math.sqrt(zoom);
        ctx.stroke();
        ctx.restore();
      }

      const focalWorldX = -camX / zoom;
      const focalWorldY = -camY / zoom;

      // Screen-space collision boxes to prevent overlapping label clutter on large folders
      const placedLabelBoxes: Array<{ minX: number; maxX: number; minY: number; maxY: number }> = [];
      const pendingLabels: Array<{
        node: FileNode;
        radius: number;
        isFocusCenter: boolean;
        priority: number;
      }> = [];

      // --- 3. Draw Circular Nodes (100% Full Opacity by Default when No Cursor is on a Node) ---
      visibleNodes.forEach((node) => {
        if (
          node.x < viewMinX ||
          node.x > viewMaxX ||
          node.y < viewMinY ||
          node.y > viewMaxY
        ) {
          return;
        }

        const isFocusCenter = node.id === hoveredNodeId;
        const isDirectFocusNeighbor = hasDirectHoverFocus
          ? focusNodeIds.has(node.id)
          : neighborIds.has(node.id);

        const prevMorph = hoverMorphMapRef.current.get(node.id) ?? 0;
        const targetMorph = isFocusCenter ? 1 : 0;
        const nextMorph = prevMorph + (targetMorph - prevMorph) * 0.25;
        hoverMorphMapRef.current.set(node.id, nextMorph);

        const prevAlpha = focusOpacityMapRef.current.get(node.id) ?? 1;
        // Full 1.0 opacity for ALL nodes when no cursor is directly on a node
        const targetAlpha = hasDirectHoverFocus
          ? isFocusCenter || isDirectFocusNeighbor
            ? 1.0
            : 0.14
          : 1.0;
        const nextAlpha = prevAlpha + (targetAlpha - prevAlpha) * 0.24;
        focusOpacityMapRef.current.set(node.id, nextAlpha);

        const baseColor = categoryColors[node.category] || '#64748b';
        const baseRadius =
          node.id === 'root'
            ? 7.8
            : node.isDirectory
              ? 5.8
              : Math.min(4.2, 2.7 + Math.sqrt(node.linesOfCode || 10) * 0.08);

        const radius = baseRadius * (1 + nextMorph * 0.45);

        ctx.save();
        ctx.globalAlpha = nextAlpha;

        if (nextMorph > 0.04) {
          ctx.beginPath();
          ctx.arc(node.x, node.y, radius + (4.5 * nextMorph) / Math.sqrt(zoom), 0, Math.PI * 2);
          ctx.fillStyle = `rgba(139, 92, 246, ${0.28 * nextMorph})`;
          ctx.fill();
        }

        if (circularNodeIds.has(node.id)) {
          ctx.beginPath();
          ctx.arc(node.x, node.y, radius + 2.5 / Math.sqrt(zoom), 0, Math.PI * 2);
          ctx.strokeStyle = '#ef4444';
          ctx.lineWidth = 1.2 / Math.sqrt(zoom);
          ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(node.x, node.y, radius, 0, Math.PI * 2);
        ctx.fillStyle = isFocusCenter ? '#8b5cf6' : baseColor;
        ctx.fill();

        ctx.lineWidth = (isFocusCenter ? 1.5 : 0.8) / Math.sqrt(zoom);
        ctx.strokeStyle = isFocusCenter
          ? '#ddd6fe'
          : 'rgba(15, 23, 42, 0.75)';
        ctx.stroke();
        ctx.restore();

        // Strict Hover-Only Subnode Names:
        // Subnode/neighbor names ONLY show while the cursor is actively on the parent node (`hasDirectHoverFocus`).
        // Clicking a node (`selectedNodeId`) only labels that single clicked node, never all its subnodes.
        if (showLabels) {
          const distToFocus = Math.hypot(node.x - focalWorldX, node.y - focalWorldY);
          const screenDistToFocus = distToFocus * zoom;
          const isCloselyZoomed =
            zoom >= 2.6 || (zoom >= 1.85 && screenDistToFocus < 160);

          const shouldShowLabel = hasDirectHoverFocus
            ? isFocusCenter || isDirectFocusNeighbor
            : node.id === selectedNodeId ||
            (node.isDirectory && zoom >= 1.45) ||
            isCloselyZoomed;

          if (shouldShowLabel) {
            const priority = isFocusCenter
              ? 100
              : node.id === selectedNodeId
                ? 90
                : node.isDirectory
                  ? 70
                  : 40;
            pendingLabels.push({ node, radius, isFocusCenter, priority });
          }
        }
      });

      // --- 4. Render De-Crowded Labels in Priority Order ---
      if (pendingLabels.length > 0) {
        pendingLabels.sort((a, b) => b.priority - a.priority);

        for (let i = 0; i < pendingLabels.length; i++) {
          const { node, radius, isFocusCenter } = pendingLabels[i];
          const fontPx = (isFocusCenter ? 12.5 : 9.5) / zoom;
          ctx.font = `${isFocusCenter || node.isDirectory ? '600' : '500'} ${fontPx}px Inter, system-ui, sans-serif`;
          const labelText =
            node.name.length > 28 && !isFocusCenter
              ? node.name.slice(0, 26) + '…'
              : node.name;

          const textMetrics = ctx.measureText(labelText);
          const padX = 5.5 / zoom;
          const padY = 2.5 / zoom;
          const boxW = textMetrics.width + padX * 2;
          const boxH = fontPx + padY * 2;

          const labelX = node.x;
          const labelY = node.y + radius + (8 / zoom) + boxH / 2;

          const minX = labelX - boxW / 2 - 2 / zoom;
          const maxX = labelX + boxW / 2 + 2 / zoom;
          const minY = labelY - boxH / 2 - 1.5 / zoom;
          const maxY = labelY + boxH / 2 + 1.5 / zoom;

          // Always draw the directly hovered node's label; skip neighbor labels if they collide with an existing label
          if (!isFocusCenter) {
            let collides = false;
            for (let b = 0; b < placedLabelBoxes.length; b++) {
              const box = placedLabelBoxes[b];
              if (minX < box.maxX && maxX > box.minX && minY < box.maxY && maxY > box.minY) {
                collides = true;
                break;
              }
            }
            if (collides) continue;
          }

          placedLabelBoxes.push({ minX, maxX, minY, maxY });

          ctx.save();
          ctx.fillStyle = isFocusCenter
            ? 'rgba(15, 23, 42, 0.95)'
            : 'rgba(15, 23, 42, 0.84)';
          ctx.strokeStyle = isFocusCenter
            ? 'rgba(139, 92, 246, 0.9)'
            : 'rgba(51, 65, 85, 0.65)';
          ctx.lineWidth = 0.85 / zoom;

          ctx.beginPath();
          ctx.roundRect(
            labelX - boxW / 2,
            labelY - boxH / 2,
            boxW,
            boxH,
            4 / zoom
          );
          ctx.fill();
          ctx.stroke();

          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = isFocusCenter
            ? '#ffffff'
            : node.isDirectory
              ? '#fde68a'
              : '#e2e8f0';
          ctx.fillText(labelText, labelX, labelY);
          ctx.restore();
        }
      }

      ctx.restore();
      animationFrameId = requestAnimationFrame(render2D);
    };

    animationFrameId = requestAnimationFrame(render2D);
    return () => cancelAnimationFrame(animationFrameId);
  }, [
    dimension,
    links,
    connectionMode,
    visibleNodes,
    visibleLinks,
    categoryColors,
    showLabels,
    showParticles,
    isFlowSimulating,
    flowSpeed,
    flowLength,
    hideWiresByDefault,
    wireColor,
    wireOpacity,
    glowIntensity,
    hoveredNodeId,
    selectedNodeId,
    hoverFocusSet,
    connectionHighlight,
    circularNodeIds,
    nodeById,
    stepPhysics,
  ]);

  // 2D Mouse Interaction Handlers (Exact Node Hit Detection + Folder-Children Coupled Dragging)
  const screenToWorld2D = (clientX: number, clientY: number) => {
    const canvas = canvas2DRef.current;
    if (!canvas) return { wx: 0, wy: 0 };
    const rect = canvas.getBoundingClientRect();
    const { x: camX, y: camY, zoom } = camera2DRef.current;
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    const wx = (sx - canvas.width / 2 - camX) / zoom;
    const wy = (sy - canvas.height / 2 - camY) / zoom;
    return { wx, wy };
  };

  /**
   * Strictly checks if the cursor coordinates `(wx, wy)` are directly inside the node's rendered circle radius.
   */
  const findNodeAt2D = (wx: number, wy: number): FileNode | null => {
    for (let i = visibleNodes.length - 1; i >= 0; i--) {
      const n = visibleNodes[i];
      const baseRadius =
        n.id === 'root'
          ? 7.8
          : n.isDirectory
            ? 5.8
            : Math.min(4.2, 2.7 + Math.sqrt(n.linesOfCode || 10) * 0.08);
      const morph = hoverMorphMapRef.current.get(n.id) ?? 0;
      const exactRadius = baseRadius * (1 + morph * 0.45);
      const dx = wx - n.x;
      const dy = wy - n.y;
      if (dx * dx + dy * dy <= exactRadius * exactRadius) {
        return n;
      }
    }
    return null;
  };

  const handle2DMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const { wx, wy } = screenToWorld2D(e.clientX, e.clientY);
    const hit = findNodeAt2D(wx, wy);
    if (hit) {
      setSelectedNodeId(hit.id);
      setHoveredNodeId(hit.id);
      drag2DStateRef.current.draggedNode = hit;
      hit.fx = hit.x;
      hit.fy = hit.y;
    } else {
      drag2DStateRef.current.isPanning = true;
    }
    drag2DStateRef.current.lastX = e.clientX;
    drag2DStateRef.current.lastY = e.clientY;
  };

  const handle2DMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const { wx, wy } = screenToWorld2D(e.clientX, e.clientY);
    const state = drag2DStateRef.current;

    if (state.draggedNode) {
      const dragged = state.draggedNode;
      const deltaX = wx - dragged.x;
      const deltaY = wy - dragged.y;

      dragged.fx = wx;
      dragged.fy = wy;
      dragged.x = wx;
      dragged.y = wy;
      dragged.targetX = wx;
      dragged.targetY = wy;
      setHoveredNodeId(dragged.id);

      // When dragging a folder, move all child subfolders and files along with it so they trail and auto-adjust in a circle!
      if (dragged.isDirectory) {
        const prefix = dragged.id === 'root' ? '' : `${dragged.id}/`;
        visibleNodes.forEach((child) => {
          if (child.id === dragged.id) return;
          const isDescendant =
            dragged.id === 'root' ||
            child.parentId === dragged.id ||
            child.path.startsWith(prefix);

          if (isDescendant) {
            if (child.isDirectory) {
              child.x += deltaX * 0.88;
              child.y += deltaY * 0.88;
              child.targetX = (child.targetX ?? child.x) + deltaX;
              child.targetY = (child.targetY ?? child.y) + deltaY;
            } else {
              // Give child files an immediate coupled impulse so they travel with the folder and settle into a circle around it
              child.x += deltaX * 0.72;
              child.y += deltaY * 0.72;
            }
          }
        });
      }
      return;
    }

    if (state.isPanning) {
      const dx = e.clientX - state.lastX;
      const dy = e.clientY - state.lastY;
      camera2DRef.current.x += dx;
      camera2DRef.current.y += dy;
      state.lastX = e.clientX;
      state.lastY = e.clientY;
      return;
    }

    const directHit = findNodeAt2D(wx, wy);
    setHoveredNodeId(directHit ? directHit.id : null);

    if (canvas2DRef.current) {
      canvas2DRef.current.style.cursor = directHit ? 'pointer' : 'grab';
    }
  };

  const handle2DMouseLeave = () => {
    setHoveredNodeId(null);
    handle2DMouseUp();
  };

  const handle2DMouseUp = () => {
    if (drag2DStateRef.current.draggedNode) {
      const dropped = drag2DStateRef.current.draggedNode;
      dropped.fx = null;
      dropped.fy = null;

      // If a file node was dragged individually, update its angle on its parent folder's circle so it auto-adjusts cleanly on the ring!
      if (!dropped.isDirectory && dropped.parentId) {
        const parent = nodeById.get(dropped.parentId);
        const existingOffset = childLocalOffsetsRef.current.get(dropped.id);
        if (parent && existingOffset) {
          const ringR = Math.hypot(existingOffset.dx, existingOffset.dy) || 28;
          const newAngle = Math.atan2(dropped.y - parent.y, dropped.x - parent.x);
          const newDx = Math.cos(newAngle) * ringR;
          const newDy = Math.sin(newAngle) * ringR;
          childLocalOffsetsRef.current.set(dropped.id, {
            ...existingOffset,
            dx: newDx,
            dy: newDy,
          });
          dropped.targetX = parent.x + newDx;
          dropped.targetY = parent.y + newDy;
        }
      } else if (dropped.isDirectory) {
        // Keep dropped folder inside the dynamic global circular envelope and lock its new resting target
        const distOrigin = Math.hypot(dropped.x, dropped.y);
        const maxGlobalR = globalEnvelopeRadius2DRef.current || 420;
        if (distOrigin > maxGlobalR && distOrigin > 0) {
          dropped.targetX = (dropped.x / distOrigin) * maxGlobalR;
          dropped.targetY = (dropped.y / distOrigin) * maxGlobalR;
        } else {
          dropped.targetX = dropped.x;
          dropped.targetY = dropped.y;
        }
      }
    }
    drag2DStateRef.current.draggedNode = null;
    drag2DStateRef.current.isPanning = false;
  };

  const handle2DWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    const factor = e.deltaY < 0 ? 1.12 : 0.9;
    camera2DRef.current.zoom = Math.min(4, Math.max(0.2, camera2DRef.current.zoom * factor));
  };

  // ============================================================================
  // 10. 3D SPATIAL FORCE-DIRECTED GRAPH RENDERER (SPHERICAL TREE & NEON LASER FLOW)
  // ============================================================================

  const mount3DRef = useRef<HTMLDivElement | null>(null);
  const orbit3DRef = useRef({
    theta: 0.55,
    phi: 1.15,
    radius: 560,
    target: new THREE.Vector3(0, 0, 0),
    isDragging: false,
    isPanning: false,
    lastX: 0,
    lastY: 0,
  });

  const latestStateRef = useRef({
    visibleNodes,
    visibleLinks,
    connectionMode,
    nodeById,
    categoryColors,
    hoveredNodeId,
    inspectedNodeId,
    hoverFocusSet,
    connectionHighlight,
    showLabels,
    showParticles,
    isFlowSimulating,
    flowSpeed,
    flowLength,
    hideWiresByDefault,
    wireColor,
    wireOpacity,
    glowIntensity,
    isRotating,
    rotationSpeed,
    rotationDirection,
    stepPhysics,
  });

  useEffect(() => {
    latestStateRef.current = {
      visibleNodes,
      visibleLinks,
      connectionMode,
      nodeById,
      categoryColors,
      hoveredNodeId,
      inspectedNodeId,
      hoverFocusSet,
      connectionHighlight,
      showLabels,
      showParticles,
      isFlowSimulating,
      flowSpeed,
      flowLength,
      hideWiresByDefault,
      wireColor,
      wireOpacity,
      glowIntensity,
      isRotating,
      rotationSpeed,
      rotationDirection,
      stepPhysics,
    };
  }, [
    visibleNodes,
    visibleLinks,
    connectionMode,
    nodeById,
    categoryColors,
    hoveredNodeId,
    inspectedNodeId,
    hoverFocusSet,
    connectionHighlight,
    showLabels,
    showParticles,
    isFlowSimulating,
    flowSpeed,
    flowLength,
    hideWiresByDefault,
    wireColor,
    wireOpacity,
    glowIntensity,
    isRotating,
    rotationSpeed,
    rotationDirection,
    stepPhysics,
  ]);

  useEffect(() => {
    if (nodes.length > 0) {
      orbit3DRef.current.radius = Math.min(
        1150,
        Math.max(520, 260 + Math.sqrt(nodes.length) * 22)
      );
      orbit3DRef.current.target.set(0, 0, 0);
    }
  }, [nodes.length]);

  useEffect(() => {
    if (dimension !== '3d') return;
    const container = mount3DRef.current;
    if (!container) return;

    const width = container.clientWidth || 900;
    const height = container.clientHeight || 650;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color('#060913');
    scene.fog = new THREE.FogExp2('#060913', 0.00045);

    const camera = new THREE.PerspectiveCamera(55, width / height, 1, 5000);
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.innerHTML = '';
    container.appendChild(renderer.domElement);

    const ambientLight = new THREE.AmbientLight(0xffffff, 0.85);
    scene.add(ambientLight);

    const pointLight1 = new THREE.PointLight(0x38bdf8, 2.4, 1800);
    pointLight1.position.set(320, 380, 320);
    scene.add(pointLight1);

    const pointLight2 = new THREE.PointLight(0xa855f7, 1.8, 1800);
    pointLight2.position.set(-320, -280, -220);
    scene.add(pointLight2);

    const polarGrid = new THREE.PolarGridHelper(520, 16, 8, 64, 0x1e293b, 0x0f172a);
    polarGrid.position.y = -260;
    scene.add(polarGrid);

    const fileSphereGeo = new THREE.SphereGeometry(5.2, 28, 28);
    const folderSphereGeo = new THREE.SphereGeometry(7.8, 32, 32);
    const hoveredSphereGeo = new THREE.SphereGeometry(8.8, 36, 36);

    const createSoftGlowTexture = () => {
      const gCanvas = document.createElement('canvas');
      gCanvas.width = 64;
      gCanvas.height = 64;
      const gCtx = gCanvas.getContext('2d');
      if (gCtx) {
        const grad = gCtx.createRadialGradient(32, 32, 4, 32, 32, 30);
        grad.addColorStop(0, 'rgba(168, 85, 247, 0.85)');
        grad.addColorStop(0.5, 'rgba(56, 189, 248, 0.28)');
        grad.addColorStop(1, 'rgba(15, 23, 42, 0)');
        gCtx.fillStyle = grad;
        gCtx.fillRect(0, 0, 64, 64);
      }
      return new THREE.CanvasTexture(gCanvas);
    };
    const softGlowTexture = createSoftGlowTexture();

    const nodeMeshMap = new Map<string, THREE.Mesh>();
    const nodeHaloMap = new Map<string, THREE.Sprite>();
    const labelSpriteMap = new Map<string, THREE.Sprite>();
    const nodeGroup = new THREE.Group();
    scene.add(nodeGroup);

    const normalLineGeo = new THREE.BufferGeometry();
    const normalLineMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.42,
    });
    const normalLineSegments = new THREE.LineSegments(normalLineGeo, normalLineMat);
    normalLineSegments.frustumCulled = false;
    scene.add(normalLineSegments);

    const glowLineGeo = new THREE.BufferGeometry();
    const glowLineMat = new THREE.LineBasicMaterial({
      color: 0xa855f7,
      transparent: true,
      opacity: 0.95,
    });
    const glowLineSegments = new THREE.LineSegments(glowLineGeo, glowLineMat);
    glowLineSegments.frustumCulled = false;
    scene.add(glowLineSegments);

    // 3D Linear Neon Laser Flow Segments (Continuous Non-Blinking Energy Streaks along Wires)
    const maxFlowStreaks = 12000;
    const flowStreakPositions = new Float32Array(maxFlowStreaks * 6); // 2 vertices (tail, head) * 3 coords per streak
    const flowStreakColors = new Float32Array(maxFlowStreaks * 6);
    const flowLaserGeo = new THREE.BufferGeometry();
    flowLaserGeo.setAttribute('position', new THREE.BufferAttribute(flowStreakPositions, 3));
    flowLaserGeo.setAttribute('color', new THREE.BufferAttribute(flowStreakColors, 3));

    const flowLaserMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.95,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const flowLaserSegments = new THREE.LineSegments(flowLaserGeo, flowLaserMat);
    flowLaserSegments.frustumCulled = false;
    scene.add(flowLaserSegments);

    const createLabelSprite = (text: string, colorHex: string) => {
      const lCanvas = document.createElement('canvas');
      lCanvas.width = 256;
      lCanvas.height = 56;
      const lCtx = lCanvas.getContext('2d');
      if (lCtx) {
        lCtx.font = '600 18px Inter, system-ui, sans-serif';
        lCtx.textAlign = 'center';
        lCtx.textBaseline = 'middle';
        lCtx.fillStyle = 'rgba(15, 23, 42, 0.88)';

        const rx = 20, ry = 10, rw = 216, rh = 36, rad = 8;
        lCtx.beginPath();
        lCtx.moveTo(rx + rad, ry);
        lCtx.lineTo(rx + rw - rad, ry);
        lCtx.quadraticCurveTo(rx + rw, ry, rx + rw, ry + rad);
        lCtx.lineTo(rx + rw, ry + rh - rad);
        lCtx.quadraticCurveTo(rx + rw, ry + rh, rx + rw - rad, ry + rh);
        lCtx.lineTo(rx + rad, ry + rh);
        lCtx.quadraticCurveTo(rx, ry + rh, rx, ry + rh - rad);
        lCtx.lineTo(rx, ry + rad);
        lCtx.quadraticCurveTo(rx, ry, rx + rad, ry);
        lCtx.closePath();
        lCtx.fill();

        lCtx.strokeStyle = colorHex;
        lCtx.lineWidth = 1.5;
        lCtx.stroke();
        lCtx.fillStyle = '#f8fafc';
        lCtx.fillText(text.length > 22 ? text.slice(0, 20) + '…' : text, 128, 28);
      }

      const texture = new THREE.CanvasTexture(lCanvas);
      const spriteMat = new THREE.SpriteMaterial({
        map: texture,
        transparent: true,
        depthTest: false,
      });
      const sprite = new THREE.Sprite(spriteMat);
      sprite.scale.set(28, 6.2, 1);
      return sprite;
    };

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    const handlePointerDown = (e: MouseEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);

      const meshes = Array.from(nodeMeshMap.values());
      const intersects = raycaster.intersectObjects(meshes, false);
      if (intersects.length > 0) {
        const hitMesh = intersects[0].object as THREE.Mesh;
        const nodeId = hitMesh.userData.nodeId;
        if (nodeId) {
          setSelectedNodeId(nodeId);
          return;
        }
      }

      orbit3DRef.current.isDragging = e.button === 0;
      orbit3DRef.current.isPanning = e.button === 2 || e.shiftKey;
      orbit3DRef.current.lastX = e.clientX;
      orbit3DRef.current.lastY = e.clientY;
    };

    const handlePointerMove = (e: MouseEvent) => {
      const orb = orbit3DRef.current;
      if (orb.isDragging) {
        const dx = e.clientX - orb.lastX;
        const dy = e.clientY - orb.lastY;
        orb.theta -= dx * 0.0065;
        orb.phi = Math.max(0.15, Math.min(Math.PI - 0.15, orb.phi - dy * 0.0065));
        orb.lastX = e.clientX;
        orb.lastY = e.clientY;
        return;
      }

      if (orb.isPanning) {
        const dx = e.clientX - orb.lastX;
        const dy = e.clientY - orb.lastY;
        orb.target.x -= dx * 0.6;
        orb.target.y += dy * 0.6;
        orb.lastX = e.clientX;
        orb.lastY = e.clientY;
        return;
      }

      const rect = renderer.domElement.getBoundingClientRect();
      const mouseX = e.clientX - rect.left;
      const mouseY = e.clientY - rect.top;
      pointer.x = (mouseX / rect.width) * 2 - 1;
      pointer.y = -(mouseY / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);

      // Strictly trigger hover focus when raycaster directly hits a 3D node mesh
      const meshes = Array.from(nodeMeshMap.values());
      const intersects = raycaster.intersectObjects(meshes, false);
      if (intersects.length > 0) {
        const hitNodeId = intersects[0].object.userData.nodeId;
        setHoveredNodeId(hitNodeId || null);
        renderer.domElement.style.cursor = 'pointer';
      } else {
        setHoveredNodeId(null);
        renderer.domElement.style.cursor = 'grab';
      }
    };

    const handlePointerUp = () => {
      orbit3DRef.current.isDragging = false;
      orbit3DRef.current.isPanning = false;
    };

    const handleWheel = (e: WheelEvent) => {
      e.preventDefault();
      orbit3DRef.current.radius = Math.max(
        120,
        Math.min(1600, orbit3DRef.current.radius + e.deltaY * 0.45)
      );
    };

    const domElem = renderer.domElement;
    domElem.addEventListener('mousedown', handlePointerDown);
    domElem.addEventListener('mousemove', handlePointerMove);
    window.addEventListener('mouseup', handlePointerUp);
    domElem.addEventListener('wheel', handleWheel, { passive: false });

    const resizeObserver = new ResizeObserver(() => {
      if (!container) return;
      const w = container.clientWidth;
      const h = container.clientHeight;
      if (w > 0 && h > 0) {
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }
    });
    resizeObserver.observe(container);

    let animId: number;
    let particleClock = 0;
    let lastFpsCheck = performance.now();
    let frames = 0;

    const animate3D = (now: number) => {
      frames++;
      const shouldUpdateHud = now - lastFpsCheck >= 500;
      if (shouldUpdateHud) {
        setFps(Math.min(60, Math.round((frames * 1000) / (now - lastFpsCheck))));
        frames = 0;
        lastFpsCheck = now;
      }

      const state = latestStateRef.current;
      particleClock = (particleClock + 0.009 * state.flowSpeed) % 1;
      state.stepPhysics();

      const orb = orbit3DRef.current;

      if (
        state.isRotating &&
        state.rotationSpeed > 0 &&
        !orb.isDragging &&
        !orb.isPanning &&
        !state.hoveredNodeId
      ) {
        orb.theta += 0.0038 * state.rotationSpeed * state.rotationDirection;
      }

      camera.position.x = orb.target.x + orb.radius * Math.sin(orb.phi) * Math.sin(orb.theta);
      camera.position.y = orb.target.y + orb.radius * Math.cos(orb.phi);
      camera.position.z = orb.target.z + orb.radius * Math.sin(orb.phi) * Math.cos(orb.theta);
      camera.lookAt(orb.target);
      camera.updateMatrixWorld();

      const currentIds = new Set(state.visibleNodes.map((n) => n.id));

      nodeMeshMap.forEach((mesh, id) => {
        if (!currentIds.has(id)) {
          nodeGroup.remove(mesh);
          nodeMeshMap.delete(id);
        }
      });
      nodeHaloMap.forEach((halo, id) => {
        if (!currentIds.has(id)) {
          nodeGroup.remove(halo);
          nodeHaloMap.delete(id);
        }
      });
      labelSpriteMap.forEach((sprite, id) => {
        if (!currentIds.has(id)) {
          nodeGroup.remove(sprite);
          labelSpriteMap.delete(id);
        }
      });

      const activeFocusId = state.hoveredNodeId;
      const hasDirectHoverFocus = Boolean(activeFocusId);
      const { focusNodeIds, focusLinkIds } = state.hoverFocusSet;
      const { neighborIds } = state.connectionHighlight;

      state.visibleNodes.forEach((node) => {
        const colorHex = state.categoryColors[node.category] || '#64748b';
        let mesh = nodeMeshMap.get(node.id);
        if (!mesh) {
          const mat = new THREE.MeshPhysicalMaterial({
            color: colorHex,
            roughness: 0.18,
            metalness: 0.15,
            clearcoat: 0.6,
            emissive: colorHex,
            emissiveIntensity: 0.35,
            transparent: true,
          });
          mesh = new THREE.Mesh(node.isDirectory ? folderSphereGeo : fileSphereGeo, mat);
          mesh.userData = { nodeId: node.id };
          nodeGroup.add(mesh);
          nodeMeshMap.set(node.id, mesh);

          const haloMat = new THREE.SpriteMaterial({
            map: softGlowTexture,
            color: 0xa855f7,
            transparent: true,
            opacity: 0,
            depthWrite: false,
            blending: THREE.AdditiveBlending,
          });
          const halo = new THREE.Sprite(haloMat);
          halo.scale.set(34, 34, 1);
          nodeGroup.add(halo);
          nodeHaloMap.set(node.id, halo);
        }

        const isFocusCenter = node.id === activeFocusId;
        const isInspected = node.id === state.inspectedNodeId;
        const isNeighbor = hasDirectHoverFocus
          ? focusNodeIds.has(node.id)
          : neighborIds.has(node.id);
        // Only dim non-neighbor nodes when the cursor is directly hovering on a node
        const isDimmed = hasDirectHoverFocus && !isNeighbor;

        const desiredGeo = isFocusCenter
          ? hoveredSphereGeo
          : node.isDirectory
            ? folderSphereGeo
            : fileSphereGeo;
        if (mesh.geometry !== desiredGeo) {
          mesh.geometry = desiredGeo;
        }

        mesh.position.set(node.x, node.y, node.z);
        const scale = isFocusCenter ? 1.25 : isInspected ? 1.12 : 1.0;
        mesh.scale.setScalar(scale);

        const distToCamera = camera.position.distanceTo(mesh.position);
        const closeDistanceThreshold = node.isDirectory ? 340 : 235;
        const isCameraZoomedCloseToNode = distToCamera < closeDistanceThreshold;

        // Strict Hover-Only Subnode Names in 3D: subnode labels only show while directly hovering parent
        const shouldShowThisLabel =
          state.showLabels &&
          (isFocusCenter ||
            (hasDirectHoverFocus && isNeighbor) ||
            (!hasDirectHoverFocus && (isInspected || isCameraZoomedCloseToNode)));

        let sprite = labelSpriteMap.get(node.id);
        if (shouldShowThisLabel && !sprite) {
          sprite = createLabelSprite(node.name, colorHex);
          nodeGroup.add(sprite);
          labelSpriteMap.set(node.id, sprite);
        }

        const mat = mesh.material as THREE.MeshPhysicalMaterial;
        mat.color.set(isFocusCenter ? '#8b5cf6' : colorHex);
        mat.emissive.set(isFocusCenter ? '#8b5cf6' : isInspected ? '#00f0ff' : colorHex);
        mat.emissiveIntensity = isFocusCenter
          ? 1.15 * state.glowIntensity
          : isNeighbor && hasDirectHoverFocus
            ? 0.65 * state.glowIntensity
            : 0.35;
        // 100% full opacity (1.0) by default when no cursor is directly on a node
        mat.opacity = isDimmed ? 0.12 : 1.0;

        const halo = nodeHaloMap.get(node.id);
        if (halo) {
          halo.position.set(node.x, node.y, node.z);
          const hMat = halo.material as THREE.SpriteMaterial;
          hMat.opacity = isFocusCenter ? 0.85 : isInspected ? 0.45 : 0;
        }

        if (sprite) {
          const nodeRadius = (node.isDirectory ? 7.8 : 5.2) * scale;
          const outLen = Math.hypot(node.x, node.y, node.z) || 1;
          const offsetDist = nodeRadius + 10;
          const ox = (node.x / outLen) * 4;
          const oy = offsetDist;
          const oz = (node.z / outLen) * 4;

          sprite.position.set(node.x + ox, node.y + oy, node.z + oz);
          sprite.visible = shouldShowThisLabel && (!isDimmed || isFocusCenter || isNeighbor);

          if (sprite.visible) {
            const sMat = sprite.material as THREE.SpriteMaterial;
            const zoomAlpha =
              isFocusCenter || isInspected || (hasDirectHoverFocus && isNeighbor)
                ? 1.0
                : Math.min(1, Math.max(0.15, (closeDistanceThreshold - distToCamera) / 95));
            sMat.opacity = zoomAlpha;
            const compactScale = isFocusCenter || isInspected ? 30 : 24;
            sprite.scale.set(compactScale, compactScale * 0.22, 1);
          }
        }
      });

      const normalPositions: number[] = [];
      const normalColors: number[] = [];
      const glowPositions: number[] = [];
      let pIdx = 0;
      let activeFlowWires3D = 0;
      const unifiedWireThreeColor = new THREE.Color(state.wireColor || '#64748b');

      const pushStreakSegment3D = (
        x0: number,
        y0: number,
        z0: number,
        dx: number,
        dy: number,
        dz: number,
        tStart: number,
        tEnd: number,
        isHighlighted: boolean
      ) => {
        if (pIdx >= maxFlowStreaks || tEnd <= tStart + 0.002) return;
        const baseIdx = pIdx * 6;
        flowStreakPositions[baseIdx] = x0 + dx * tStart;
        flowStreakPositions[baseIdx + 1] = y0 + dy * tStart;
        flowStreakPositions[baseIdx + 2] = z0 + dz * tStart;
        flowStreakPositions[baseIdx + 3] = x0 + dx * tEnd;
        flowStreakPositions[baseIdx + 4] = y0 + dy * tEnd;
        flowStreakPositions[baseIdx + 5] = z0 + dz * tEnd;

        if (isHighlighted) {
          flowStreakColors[baseIdx] = 0.66;
          flowStreakColors[baseIdx + 1] = 0.33;
          flowStreakColors[baseIdx + 2] = 0.97;
          flowStreakColors[baseIdx + 3] = 0.98;
          flowStreakColors[baseIdx + 4] = 0.82;
          flowStreakColors[baseIdx + 5] = 1.0;
        } else {
          flowStreakColors[baseIdx] = 0.0;
          flowStreakColors[baseIdx + 1] = 0.75;
          flowStreakColors[baseIdx + 2] = 1.0;
          flowStreakColors[baseIdx + 3] = 0.75;
          flowStreakColors[baseIdx + 4] = 0.98;
          flowStreakColors[baseIdx + 5] = 1.0;
        }
        pIdx++;
      };

      state.visibleLinks.forEach((link, linkIdx) => {
        const s = state.nodeById.get(link.source);
        const t = state.nodeById.get(link.target);
        if (!s || !t) return;

        const isHighlighted = hasDirectHoverFocus
          ? focusLinkIds.has(link.id)
          : false;

        if (state.hideWiresByDefault && !isHighlighted) {
          return;
        }

        if (isHighlighted) {
          glowPositions.push(s.x, s.y, s.z, t.x, t.y, t.z);
        } else {
          normalPositions.push(s.x, s.y, s.z, t.x, t.y, t.z);
          const c = link.isCircular ? new THREE.Color('#ef4444') : unifiedWireThreeColor;
          normalColors.push(c.r, c.g, c.b, c.r, c.g, c.b);
        }

        // 3D Linear Neon Laser Streaks (Continuous with Wrap-Around Splitting, Never Shuts Off on Hover)
        if (
          state.isFlowSimulating &&
          state.showParticles &&
          (link.type === 'dependency' || state.connectionMode === 'structure' || isHighlighted)
        ) {
          activeFlowWires3D++;
          const baseStreakLen = Math.max(0.03, Math.min(0.85, state.flowLength));
          const streakLen = isHighlighted ? Math.min(0.9, baseStreakLen * 1.2) : baseStreakLen;
          const dx = s.x - t.x;
          const dy = s.y - t.y;
          const dz = s.z - t.z;

          for (let pulse = 0; pulse < 2; pulse++) {
            const tHead = (particleClock + linkIdx * 0.13 + pulse * 0.5) % 1;
            const tTail = tHead - streakLen;
            if (tTail >= 0) {
              pushStreakSegment3D(t.x, t.y, t.z, dx, dy, dz, tTail, tHead, isHighlighted);
            } else {
              // Split across 1.0 -> 0.0 boundary so 3D neon streaks never blink off
              pushStreakSegment3D(t.x, t.y, t.z, dx, dy, dz, 1 + tTail, 1.0, isHighlighted);
              pushStreakSegment3D(t.x, t.y, t.z, dx, dy, dz, 0.0, tHead, isHighlighted);
            }
          }
        }
      });

      if (shouldUpdateHud) {
        setActiveFlowWireCount(activeFlowWires3D);
      }

      flowLaserGeo.setDrawRange(0, pIdx * 2);
      flowLaserGeo.attributes.position.needsUpdate = true;
      flowLaserGeo.attributes.color.needsUpdate = true;

      normalLineGeo.setAttribute(
        'position',
        new THREE.Float32BufferAttribute(normalPositions, 3)
      );
      normalLineGeo.setAttribute(
        'color',
        new THREE.Float32BufferAttribute(normalColors, 3)
      );
      normalLineMat.opacity = hasDirectHoverFocus ? 0.06 : state.wireOpacity;

      glowLineGeo.setAttribute(
        'position',
        new THREE.Float32BufferAttribute(glowPositions, 3)
      );

      renderer.render(scene, camera);
      animId = requestAnimationFrame(animate3D);
    };

    animId = requestAnimationFrame(animate3D);

    return () => {
      cancelAnimationFrame(animId);
      resizeObserver.disconnect();
      window.removeEventListener('mouseup', handlePointerUp);
      domElem.removeEventListener('mousedown', handlePointerDown);
      domElem.removeEventListener('mousemove', handlePointerMove);
      domElem.removeEventListener('wheel', handleWheel);
      renderer.dispose();
    };
  }, [dimension]);

  // Camera Focus / Reset Helpers
  const handleResetView = () => {
    camera2DRef.current = { x: 0, y: 0, zoom: 0.92 };
    orbit3DRef.current.radius = 560;
    orbit3DRef.current.target.set(0, 0, 0);
  };

  const focusOnNode = (node: FileNode) => {
    setSelectedNodeId(node.id);
    if (dimension === '2d') {
      camera2DRef.current.x = -node.x * camera2DRef.current.zoom;
      camera2DRef.current.y = -node.y * camera2DRef.current.zoom;
    } else {
      orbit3DRef.current.target.set(node.x, node.y, node.z);
      orbit3DRef.current.radius = 280;
    }
  };

  const openCodeEditorForNode = (node: FileNode) => {
    if (node.isDirectory) return;
    setEditingFilePath(node.path);
    setEditingFileContent(node.content);
    setIsCodeModalOpen(true);
  };

  const handleSaveEditedFile = async () => {
    const targetPath = editingFilePath.trim();
    if (!targetPath) return;

    const handle = fileHandlesMapRef.current.get(targetPath);
    if (handle && typeof handle.createWritable === 'function') {
      try {
        const writable = await handle.createWritable();
        await writable.write(editingFileContent);
        await writable.close();
        setScanStatus(`Saved changes directly to disk: ${targetPath}`);
        setTimeout(() => setScanStatus(null), 3000);
      } catch {
        setScanStatus(`Updated in-memory AST for ${targetPath} (read-only file handle)`);
        setTimeout(() => setScanStatus(null), 3000);
      }
    }

    setFileMap((prev) => ({
      ...prev,
      [targetPath]: editingFileContent,
    }));
    setSelectedNodeId(targetPath);
    setIsCodeModalOpen(false);
  };

  const handleAddNewFile = async () => {
    const clean = newFilePathInput.trim().replace(/^\/+/, '');
    if (!clean) return;
    const isPy = clean.endsWith('.py');
    const defaultTemplate = isPy
      ? `def main():\n    pass\n`
      : `export function initModule() {\n  return true;\n}\n`;
    setFileMap((prev) => ({
      ...prev,
      [clean]: defaultTemplate,
    }));
    setNewFilePathInput('');
    setEditingFilePath(clean);
    setEditingFileContent(defaultTemplate);
    setSelectedNodeId(clean);
  };

  // ============================================================================
  // 11. RENDER UI SHELL
  // ============================================================================

  const hasLoadedProject = Object.keys(fileMap).length > 0;
  const totalFiles = useMemo(() => nodes.filter((n) => !n.isDirectory).length, [nodes]);
  const totalFolders = useMemo(() => nodes.filter((n) => n.isDirectory).length, [nodes]);
  const totalDepLinks = useMemo(
    () => links.filter((l) => l.type === 'dependency').length,
    [links]
  );

  const isFullScreenWorkspace = !isLeftPanelOpen && !isRightPanelOpen;

  return (
    <div
      onDragOver={handleWindowDragOver}
      onDragLeave={handleWindowDragLeave}
      onDrop={handleWindowDrop}
      className="flex flex-col h-screen w-full bg-[#060913] text-slate-100 font-sans overflow-hidden select-none relative"
    >
      {/* Custom Obsidian-Neon Scrollbar & Range Slider Theme */}
      <style>{`
        /* Sleek Obsidian-Neon Scrollbars */
        * {
          scrollbar-width: thin;
          scrollbar-color: rgba(139, 92, 246, 0.55) rgba(6, 9, 19, 0.75);
        }
        ::-webkit-scrollbar {
          width: 6px;
          height: 6px;
        }
        ::-webkit-scrollbar-track {
          background: rgba(6, 9, 19, 0.85);
          border-radius: 9999px;
        }
        ::-webkit-scrollbar-thumb {
          background: linear-gradient(180deg, rgba(56, 189, 248, 0.65), rgba(139, 92, 246, 0.75));
          border-radius: 9999px;
          border: 1px solid rgba(15, 23, 42, 0.6);
        }
        ::-webkit-scrollbar-thumb:hover {
          background: linear-gradient(180deg, #00f0ff, #a855f7);
          box-shadow: 0 0 8px rgba(0, 240, 255, 0.6);
        }
        ::-webkit-scrollbar-corner {
          background: transparent;
        }

        /* Custom Neon Range Input Sliders */
        input[type="range"] {
          -webkit-appearance: none;
          appearance: none;
          background: rgba(30, 41, 59, 0.85);
          height: 5px;
          border-radius: 9999px;
          outline: none;
        }
        input[type="range"]::-webkit-slider-thumb {
          -webkit-appearance: none;
          appearance: none;
          width: 13px;
          height: 13px;
          border-radius: 50%;
          background: linear-gradient(135deg, #38bdf8, #a855f7);
          border: 1.5px solid #e2e8f0;
          box-shadow: 0 0 8px rgba(139, 92, 246, 0.75);
          cursor: pointer;
          transition: transform 0.15s ease, box-shadow 0.15s ease;
        }
        input[type="range"]::-webkit-slider-thumb:hover {
          transform: scale(1.18);
          box-shadow: 0 0 12px rgba(0, 240, 255, 0.95);
        }
      `}</style>

      {/* Hidden Directory Upload Input */}
      <input
        ref={directoryInputRef}
        type="file"
        // @ts-expect-error webkitdirectory is standard in modern browsers for recursive folder upload
        webkitdirectory="true"
        directory="true"
        multiple
        className="hidden"
        onChange={handleDirectoryInputChange}
      />

      {/* Full-Window Drag-and-Drop Overlay */}
      {isDraggingOverWindow && (
        <div className="fixed inset-0 z-50 bg-cyan-950/80 backdrop-blur-md border-4 border-dashed border-cyan-400 flex flex-col items-center justify-center p-8 pointer-events-none">
          <FolderOpen className="w-16 h-16 text-cyan-300 animate-bounce mb-4" />
          <h2 className="text-2xl font-bold text-white">Drop Project Folder to Mount & Parse AST</h2>
          <p className="text-sm text-cyan-200 mt-2">
            Recursively scans subdirectories, skips node_modules / .venv / .git, and maps all code dependencies
          </p>
        </div>
      )}

      {/* ==================== CLEAN HEADER ==================== */}
      <header className="flex items-center justify-between px-5 py-2.5 bg-slate-950/95 border-b border-slate-800/80 backdrop-blur-md z-30 relative">
        {/* Left: Brand & Title */}
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-cyan-500 via-blue-600 to-indigo-600 flex items-center justify-center shadow-lg shadow-cyan-500/20">
            <Network className="w-5 h-5 text-white" />
          </div>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-sm font-bold tracking-wide text-white">
                Codebase Topology and AST Dependency Graph
              </h1>
              <span className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                {projectName}
              </span>
              {lastSyncedAt && (
                <span className="text-[10px] text-slate-500 font-mono hidden sm:inline">
                  Synced {lastSyncedAt}
                </span>
              )}
            </div>
            <div className="flex items-center gap-3 text-[11px] text-slate-400 mt-0.5">
              <span>{totalFiles} Files</span>
              <span>•</span>
              <span>{totalFolders} Directories</span>
              <span>•</span>
              <span className="text-cyan-400 font-medium">{totalDepLinks} AST Import Links</span>
              {circularNodeIds.size > 0 && (
                <>
                  <span>•</span>
                  <span className="text-rose-400 flex items-center gap-1 font-medium">
                    <AlertTriangle className="w-3 h-3" />
                    {Math.ceil(circularNodeIds.size / 2)} Circular Deps
                  </span>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Right: Mount Folder Quick Button + Circular Profile Picture (PFP) Icon triggering Consolidated Settings Menu */}
        <div ref={settingsDropdownRef} className="relative flex items-center gap-2.5">
          <button
            onClick={handleScanLocalDirectory}
            className="hidden sm:flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-cyan-500/15 hover:bg-cyan-500/25 text-cyan-300 border border-cyan-500/30 transition"
            title="Mount Local Project Folder"
          >
            <FolderOpen className="w-3.5 h-3.5" />
            Mount Folder
          </button>

          <button
            onClick={() => setIsSettingsMenuOpen((prev) => !prev)}
            className={`group relative w-10 h-10 rounded-full p-0.5 transition-all duration-200 focus:outline-none ${isSettingsMenuOpen
                ? 'bg-gradient-to-tr from-cyan-400 via-purple-500 to-indigo-500 ring-2 ring-cyan-400/50 shadow-lg shadow-cyan-500/30'
                : 'bg-gradient-to-tr from-slate-700 via-cyan-500/60 to-indigo-500/60 hover:from-cyan-400 hover:to-indigo-500 hover:shadow-md hover:shadow-cyan-500/20'
              }`}
            title="Workspace Profile & Consolidated Settings Menu"
            aria-label="Open Settings Menu"
            aria-expanded={isSettingsMenuOpen}
          >
            <div className="w-full h-full rounded-full bg-slate-950 flex items-center justify-center overflow-hidden relative">
              <svg
                viewBox="0 0 40 40"
                className="w-full h-full"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
              >
                <defs>
                  <linearGradient id="pfpGrad" x1="0" y1="0" x2="40" y2="40" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#0f172a" />
                    <stop offset="50%" stopColor="#1e1b4b" />
                    <stop offset="100%" stopColor="#083344" />
                  </linearGradient>
                  <linearGradient id="avatarAccent" x1="8" y1="6" x2="32" y2="36" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#38bdf8" />
                    <stop offset="100%" stopColor="#a855f7" />
                  </linearGradient>
                </defs>
                <rect width="40" height="40" fill="url(#pfpGrad)" />
                <circle cx="20" cy="14.5" r="6.5" fill="url(#avatarAccent)" />
                <path
                  d="M8.5 34.5C9.8 27.8 14.3 24 20 24C25.7 24 30.2 27.8 31.5 34.5"
                  stroke="url(#avatarAccent)"
                  strokeWidth="3.2"
                  strokeLinecap="round"
                />
              </svg>
            </div>
            <span className="absolute -bottom-0.5 -right-0.5 w-4 h-4 rounded-full bg-slate-900 border border-slate-700 flex items-center justify-center text-cyan-300 shadow">
              <Settings className={`w-2.5 h-2.5 transition-transform duration-300 ${isSettingsMenuOpen ? 'rotate-90 text-cyan-400' : ''}`} />
            </span>
          </button>

          {/* Consolidated Settings Dropdown Menu */}
          {isSettingsMenuOpen && (
            <div className="absolute right-0 top-12 w-88 sm:w-96 max-h-[84vh] overflow-y-auto rounded-2xl bg-slate-950/95 border border-slate-800 shadow-2xl shadow-black/80 backdrop-blur-xl p-4 space-y-4 z-50 divide-y divide-slate-800/80">
              <div className="flex items-center justify-between pb-1">
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-full bg-gradient-to-br from-cyan-500 to-purple-600 flex items-center justify-center text-xs font-bold text-white">
                    AST
                  </div>
                  <div>
                    <div className="text-xs font-bold text-white flex items-center gap-1.5">
                      Workspace Settings
                      <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                    </div>
                    <div className="text-[11px] text-slate-400 font-mono truncate max-w-[190px]">
                      {projectName}
                    </div>
                  </div>
                </div>
                <button
                  onClick={() => setIsSettingsMenuOpen(false)}
                  className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {/* 1. Dimension & Layout Strategy Controls */}
              <div className="pt-3 space-y-3">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Viewport Dimension & Topology
                </div>

                <div className="grid grid-cols-2 gap-1.5 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
                  <button
                    onClick={() => setDimension('2d')}
                    className={`flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${dimension === '2d'
                        ? 'bg-cyan-500 text-slate-950 shadow-md shadow-cyan-500/25'
                        : 'text-slate-400 hover:text-white'
                      }`}
                  >
                    <Layers className="w-3.5 h-3.5" />
                    2D Constellation
                  </button>
                  <button
                    onClick={() => setDimension('3d')}
                    className={`flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${dimension === '3d'
                        ? 'bg-cyan-500 text-slate-950 shadow-md shadow-cyan-500/25'
                        : 'text-slate-400 hover:text-white'
                      }`}
                  >
                    <Box className="w-3.5 h-3.5" />
                    3D Spatial
                  </button>
                </div>

                <div className="space-y-1">
                  <span className="text-[11px] text-slate-400">Layout Algorithm</span>
                  <div className="grid grid-cols-3 gap-1.5 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
                    {(['force', 'tree', 'radial'] as LayoutStrategy[]).map((strat) => (
                      <button
                        key={strat}
                        onClick={() => setLayoutStrategy(strat)}
                        className={`py-1 rounded-lg text-xs font-medium capitalize transition-all ${layoutStrategy === strat
                            ? 'bg-indigo-600 text-white shadow-sm'
                            : 'text-slate-400 hover:text-white'
                          }`}
                      >
                        {strat}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-1">
                  <span className="text-[11px] text-slate-400">Edge Mapping Mode</span>
                  <div className="grid grid-cols-3 gap-1.5 bg-slate-900/90 p-1 rounded-xl border border-slate-800">
                    <button
                      onClick={() => setConnectionMode('structure')}
                      className={`flex items-center justify-center gap-1 py-1 rounded-lg text-xs font-medium transition-all ${connectionMode === 'structure'
                          ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
                          : 'text-slate-400 hover:text-white'
                        }`}
                    >
                      <Folder className="w-3 h-3" />
                      Tree
                    </button>
                    <button
                      onClick={() => setConnectionMode('dependencies')}
                      className={`flex items-center justify-center gap-1 py-1 rounded-lg text-xs font-medium transition-all ${connectionMode === 'dependencies'
                          ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                          : 'text-slate-400 hover:text-white'
                        }`}
                    >
                      <Share2 className="w-3 h-3" />
                      Imports
                    </button>
                    <button
                      onClick={() => setConnectionMode('hybrid')}
                      className={`flex items-center justify-center gap-1 py-1 rounded-lg text-xs font-medium transition-all ${connectionMode === 'hybrid'
                          ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                          : 'text-slate-400 hover:text-white'
                        }`}
                    >
                      <Sparkles className="w-3 h-3" />
                      Hybrid
                    </button>
                  </div>
                </div>
              </div>

              {/* 2. Simulation, Direct-Hover Wires & Flow Controls */}
              <div className="pt-3 space-y-3">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Wires, Import Flow & Rotation
                </div>

                <div className="bg-slate-900/80 p-3 rounded-xl border border-slate-800 space-y-2.5">
                  <div className="flex items-center justify-between text-xs">
                    <div>
                      <div className="text-slate-200 font-semibold">Hide Wires by Default</div>
                      <div className="text-[10px] text-slate-400">
                        Reveal wires only when cursor is directly on a node
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={hideWiresByDefault}
                      onChange={(e) => setHideWiresByDefault(e.target.checked)}
                      className="accent-purple-500 w-4 h-4 cursor-pointer"
                    />
                  </div>

                  {/* Global Wire Opacity Slider */}
                  <div className="space-y-1 pt-1 border-t border-slate-800/80">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-slate-400">Default Wire Opacity</span>
                      <span className="text-cyan-300 font-mono">{Math.round(wireOpacity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min="0.1"
                      max="1.0"
                      step="0.05"
                      value={wireOpacity}
                      onChange={(e) => setWireOpacity(parseFloat(e.target.value))}
                      className="w-full accent-cyan-500 cursor-pointer h-1"
                    />
                  </div>

                  {/* Global Wire Color Picker (Every Wire at Once) */}
                  <div className="flex items-center justify-between pt-1 border-t border-slate-800/80 text-xs">
                    <span className="text-slate-300">All Wires Color</span>
                    <div className="flex items-center gap-1.5">
                      {['#64748b', '#38bdf8', '#a855f7', '#10b981', '#f59e0b', '#f43f5e'].map(
                        (swatch) => (
                          <button
                            key={swatch}
                            onClick={() => setWireColor(swatch)}
                            className={`w-4 h-4 rounded-full border transition ${wireColor.toLowerCase() === swatch
                                ? 'border-white scale-110 shadow-sm'
                                : 'border-slate-700 opacity-80 hover:opacity-100'
                              }`}
                            style={{ backgroundColor: swatch }}
                            title={`Set all wires to ${swatch}`}
                          />
                        )
                      )}
                      <input
                        type="color"
                        value={wireColor}
                        onChange={(e) => setWireColor(e.target.value)}
                        className="w-6 h-5 rounded cursor-pointer bg-transparent border-0 ml-1"
                        title="Custom Global Wire Color"
                      />
                    </div>
                  </div>
                </div>

                <div className="bg-slate-900/80 p-3 rounded-xl border border-slate-800 space-y-2.5">
                  <div className="flex items-center justify-between text-xs">
                    <div>
                      <div className="text-slate-200 font-semibold">Import Flow Simulation</div>
                      <div className="text-[10px] text-slate-400">
                        All-at-once neon flow on wires ({activeFlowWireCount} active)
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={isFlowSimulating}
                      onChange={(e) => {
                        setIsFlowSimulating(e.target.checked);
                        if (e.target.checked && !showParticles) setShowParticles(true);
                      }}
                      className="accent-cyan-500 w-4 h-4 cursor-pointer"
                    />
                  </div>

                  <div className="space-y-1 pt-1 border-t border-slate-800/80">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-slate-400">Data Flow Speed</span>
                      <span className="text-cyan-300 font-mono">{flowSpeed.toFixed(1)}x</span>
                    </div>
                    <input
                      type="range"
                      min="0.2"
                      max="3.0"
                      step="0.1"
                      value={flowSpeed}
                      onChange={(e) => setFlowSpeed(parseFloat(e.target.value))}
                      className="w-full accent-cyan-500 cursor-pointer h-1"
                    />
                  </div>

                  <div className="space-y-1 pt-1 border-t border-slate-800/80">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-slate-400">Neon Flow Streak Length</span>
                      <span className="text-purple-300 font-mono">{Math.round(flowLength * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min="0.04"
                      max="0.65"
                      step="0.02"
                      value={flowLength}
                      onChange={(e) => setFlowLength(parseFloat(e.target.value))}
                      className="w-full accent-purple-500 cursor-pointer h-1"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => setIsSimulating((s) => !s)}
                    className={`flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border transition ${isSimulating
                        ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
                        : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
                      }`}
                  >
                    {isSimulating ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                    {isSimulating ? 'Physics Active' : 'Physics Paused'}
                  </button>

                  <button
                    onClick={() => setIsRotating((r) => !r)}
                    className={`flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium border transition ${isRotating
                        ? 'bg-purple-500/20 border-purple-500/50 text-purple-200'
                        : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
                      }`}
                  >
                    <RotateCw className={`w-3.5 h-3.5 ${isRotating ? 'animate-spin' : ''}`} />
                    {isRotating ? 'Rotation On' : 'Rotation Off'}
                  </button>
                </div>

                <div className="bg-slate-900/80 p-3 rounded-xl border border-slate-800 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-300 font-medium">Rotation Speed</span>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => setRotationDirection((d) => (d === 1 ? -1 : 1))}
                        className="px-1.5 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-[10px] text-slate-300 flex items-center gap-1"
                        title="Toggle Rotation Direction"
                      >
                        {rotationDirection === 1 ? (
                          <>
                            <RotateCw className="w-2.5 h-2.5 text-cyan-400" /> CW
                          </>
                        ) : (
                          <>
                            <RotateCcw className="w-2.5 h-2.5 text-purple-400" /> CCW
                          </>
                        )}
                      </button>
                      <span className="text-cyan-400 font-mono font-semibold">
                        {rotationSpeed.toFixed(1)}x
                      </span>
                    </div>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max="4.0"
                    step="0.1"
                    value={rotationSpeed}
                    onChange={(e) => {
                      const val = parseFloat(e.target.value);
                      setRotationSpeed(val);
                      if (val > 0 && !isRotating) setIsRotating(true);
                    }}
                    className="w-full accent-cyan-500 cursor-pointer"
                  />
                </div>
              </div>

              {/* 3. Side Panels & Workspace Layout Toggles */}
              <div className="pt-3 space-y-2.5">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Workspace Panels & Display
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => setIsLeftPanelOpen((o) => !o)}
                    className={`flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium border transition ${isLeftPanelOpen
                        ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-200'
                        : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
                      }`}
                  >
                    {isLeftPanelOpen ? (
                      <PanelLeftClose className="w-3.5 h-3.5" />
                    ) : (
                      <PanelLeftOpen className="w-3.5 h-3.5" />
                    )}
                    Left Explorer
                  </button>
                  <button
                    onClick={() => setIsRightPanelOpen((o) => !o)}
                    className={`flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium border transition ${isRightPanelOpen
                        ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-200'
                        : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
                      }`}
                  >
                    {isRightPanelOpen ? (
                      <PanelRightClose className="w-3.5 h-3.5" />
                    ) : (
                      <PanelRightOpen className="w-3.5 h-3.5" />
                    )}
                    AST Inspector
                  </button>
                </div>
                <button
                  onClick={() => {
                    const nextState = isFullScreenWorkspace;
                    setIsLeftPanelOpen(nextState);
                    setIsRightPanelOpen(nextState);
                  }}
                  className="w-full flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-800 transition"
                >
                  {isFullScreenWorkspace ? (
                    <>
                      <Minimize2 className="w-3.5 h-3.5 text-cyan-400" /> Restore Both Side Panels
                    </>
                  ) : (
                    <>
                      <Maximize2 className="w-3.5 h-3.5 text-cyan-400" /> Full-Screen Primary Workspace
                    </>
                  )}
                </button>
              </div>

              {/* 4. Project Mounting, Sync, Export & Guide Controls */}
              <div className="pt-3 space-y-2">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Project & Data Operations
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => {
                      setIsSettingsMenuOpen(false);
                      handleScanLocalDirectory();
                    }}
                    className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-gradient-to-r from-cyan-500 to-blue-600 text-slate-950 hover:opacity-95 transition shadow-md shadow-cyan-500/20"
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    {hasLoadedProject ? 'Switch Folder' : 'Mount Folder'}
                  </button>

                  <button
                    onClick={() => {
                      setIsSettingsMenuOpen(false);
                      handleLoadSampleArchitecture();
                    }}
                    className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-purple-500/20 hover:bg-purple-500/30 text-purple-200 border border-purple-500/40 transition"
                  >
                    <Sparkles className="w-3.5 h-3.5 text-purple-300" />
                    Sample Graph
                  </button>
                </div>

                {rootDirHandleRef.current && (
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      onClick={() => scanFromDirectoryHandle(rootDirHandleRef.current, false)}
                      className="flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-xl text-xs font-medium bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-800 transition"
                    >
                      <RotateCw className="w-3.5 h-3.5 text-cyan-400" />
                      Rescan Disk
                    </button>
                    <button
                      onClick={() => setLiveWatchEnabled((v) => !v)}
                      className={`flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-xl text-xs font-medium border transition ${liveWatchEnabled
                          ? 'bg-emerald-500/20 border-emerald-500/50 text-emerald-300'
                          : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-white'
                        }`}
                    >
                      <Activity className="w-3.5 h-3.5" />
                      {liveWatchEnabled ? 'Watching Disk' : 'Watch Off'}
                    </button>
                  </div>
                )}

                {hasLoadedProject && (
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      onClick={() => handleExportGraphReport('json')}
                      className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-800 transition"
                    >
                      <Download className="w-3.5 h-3.5 text-emerald-400" />
                      Export JSON
                    </button>
                    <button
                      onClick={() => handleExportGraphReport('mermaid')}
                      className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-800 transition"
                    >
                      <Share2 className="w-3.5 h-3.5 text-cyan-400" />
                      Export Mermaid
                    </button>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2 pt-1">
                  <button
                    onClick={handleResetView}
                    className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium bg-slate-900 hover:bg-slate-800 text-slate-300 border border-slate-800 transition"
                  >
                    <Maximize2 className="w-3.5 h-3.5 text-slate-400" />
                    Reset Camera
                  </button>
                  <button
                    onClick={() => {
                      setIsSettingsMenuOpen(false);
                      setIsHelpModalOpen(true);
                    }}
                    className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-medium bg-indigo-500/20 hover:bg-indigo-500/30 text-indigo-200 border border-indigo-500/40 transition"
                  >
                    <Info className="w-3.5 h-3.5 text-indigo-400" />
                    Setup Guide
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </header>

      {/* Scan Status Toast */}
      {scanStatus && (
        <div className="absolute top-16 left-1/2 -translate-x-1/2 z-50 flex items-center gap-2 px-4 py-2 rounded-full bg-cyan-950/90 border border-cyan-500/50 text-cyan-200 text-xs font-medium shadow-xl">
          <RefreshCw className="w-3.5 h-3.5 animate-spin text-cyan-400" />
          {scanStatus}
        </div>
      )}

      {/* ==================== MAIN 3-COLUMN WORKSPACE WITH COLLAPSIBLE PANELS ==================== */}
      <div className="flex flex-1 min-h-0 relative overflow-hidden">
        {/* ---------- LEFT COLLAPSIBLE SIDEBAR: EXPLORER, CUSTOMIZE, FILTERS ---------- */}
        <aside
          className={`bg-slate-950/90 border-slate-800/80 flex flex-col z-20 backdrop-blur-md transition-all duration-300 ease-in-out shrink-0 ${isLeftPanelOpen
              ? 'w-80 border-r opacity-100 translate-x-0'
              : 'w-0 border-r-0 opacity-0 -translate-x-full pointer-events-none overflow-hidden'
            }`}
        >
          <div className="p-3 border-b border-slate-800/80 flex items-center gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search files, functions, classes..."
                className="w-full pl-9 pr-7 py-1.5 bg-slate-900/90 border border-slate-800 rounded-lg text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-cyan-500"
              />
              {searchQuery && (
                <button
                  onClick={() => setSearchQuery('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <button
              onClick={() => setIsLeftPanelOpen(false)}
              className="p-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-800 transition shrink-0"
              title="Collapse Explorer Panel"
            >
              <PanelLeftClose className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-3 border-b border-slate-800/80 text-xs font-medium bg-slate-900/40">
            <button
              onClick={() => setLeftTab('explorer')}
              className={`py-2.5 flex items-center justify-center gap-1.5 border-b-2 transition ${leftTab === 'explorer'
                  ? 'border-cyan-400 text-cyan-300 bg-cyan-500/5'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
                }`}
            >
              <Folder className="w-3.5 h-3.5" />
              Files ({visibleNodes.length})
            </button>
            <button
              onClick={() => setLeftTab('customize')}
              className={`py-2.5 flex items-center justify-center gap-1.5 border-b-2 transition ${leftTab === 'customize'
                  ? 'border-cyan-400 text-cyan-300 bg-cyan-500/5'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
                }`}
            >
              <Palette className="w-3.5 h-3.5" />
              Customize
            </button>
            <button
              onClick={() => setLeftTab('filters')}
              className={`py-2.5 flex items-center justify-center gap-1.5 border-b-2 transition ${leftTab === 'filters'
                  ? 'border-cyan-400 text-cyan-300 bg-cyan-500/5'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
                }`}
            >
              <Filter className="w-3.5 h-3.5" />
              Filters
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-3 space-y-2">
            {leftTab === 'explorer' && (
              <>
                <div className="flex items-center gap-1.5 mb-2">
                  <input
                    type="text"
                    value={newFilePathInput}
                    onChange={(e) => setNewFilePathInput(e.target.value)}
                    placeholder="Add file e.g. src/utils/logger.ts"
                    className="flex-1 px-2.5 py-1 bg-slate-900 border border-slate-800 rounded text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500"
                  />
                  <button
                    onClick={handleAddNewFile}
                    className="p-1.5 rounded bg-cyan-500/20 text-cyan-300 hover:bg-cyan-500/30 border border-cyan-500/30"
                    title="Create Virtual File in Graph"
                  >
                    <Plus className="w-3.5 h-3.5" />
                  </button>
                </div>

                <div className="space-y-1">
                  {visibleNodes.map((node) => {
                    const isSelected = node.id === inspectedNodeId;
                    const isNeighbor = connectionHighlight.neighborIds.has(node.id);
                    const dotColor = categoryColors[node.category] || '#64748b';
                    return (
                      <div
                        key={node.id}
                        onClick={() => focusOnNode(node)}
                        onMouseEnter={() => setHoveredNodeId(node.id)}
                        onMouseLeave={() => setHoveredNodeId(null)}
                        className={`group flex items-center justify-between px-2.5 py-1.5 rounded-lg text-xs cursor-pointer transition ${isSelected
                            ? 'bg-cyan-500/20 border border-cyan-500/50 text-white'
                            : isNeighbor && inspectedNodeId
                              ? 'bg-slate-800/80 text-cyan-200 border border-slate-700'
                              : 'hover:bg-slate-900 text-slate-300 border border-transparent'
                          }`}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="w-2.5 h-2.5 rounded-full shrink-0"
                            style={{
                              backgroundColor: dotColor,
                              boxShadow: isSelected ? `0 0 8px ${dotColor}` : undefined,
                            }}
                          />
                          <span className="truncate font-medium">{node.path}</span>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0 ml-2">
                          {circularNodeIds.has(node.id) && (
                            <span title="Involved in Circular Dependency">
                              <AlertTriangle className="w-3.5 h-3.5 text-rose-400" />
                            </span>
                          )}
                          {!node.isDirectory && (
                            <span className="text-[10px] text-slate-500 group-hover:text-slate-300">
                              {node.exports.length} exp / {node.imports.length} imp
                            </span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}

            {leftTab === 'customize' && (
              <div className="space-y-4">
                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-2">
                  <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                    <Sliders className="w-3.5 h-3.5 text-cyan-400" />
                    Node Grouping & Clustering
                  </label>
                  <div className="grid grid-cols-2 gap-1.5">
                    {(
                      [
                        { id: 'directory', label: 'By Directory' },
                        { id: 'extension', label: 'By Extension' },
                        { id: 'layer', label: 'By Arch Layer' },
                        { id: 'none', label: 'Constellation' },
                      ] as { id: GroupingMode; label: string }[]
                    ).map((g) => (
                      <button
                        key={g.id}
                        onClick={() => setGroupingMode(g.id)}
                        className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border text-left transition ${groupingMode === g.id
                            ? 'bg-cyan-500/20 border-cyan-500/50 text-cyan-300'
                            : 'bg-slate-950/60 border-slate-800 text-slate-400 hover:text-white'
                          }`}
                      >
                        {g.label}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Palette Presets + Custom Palette Preset */}
                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Palette Presets
                    </label>
                    <button
                      onClick={handleResetCustomPalette}
                      className="text-[10px] text-cyan-400 hover:underline"
                      title="Reset Custom Palette to default custom colors"
                    >
                      Reset Custom
                    </button>
                  </div>

                  <div className="grid grid-cols-1 gap-1.5">
                    {Object.keys(allColorPresets).map((presetName) => {
                      const isUserSaved = Boolean(savedCustomPresets[presetName]);
                      const isCustomPreset = presetName === 'Custom Palette' || isUserSaved;
                      return (
                        <button
                          key={presetName}
                          onClick={() => {
                            setActivePreset(presetName);
                            setCategoryColors(allColorPresets[presetName]);
                          }}
                          className={`flex items-center justify-between px-3 py-1.5 rounded-lg text-xs font-medium border transition ${activePreset === presetName
                              ? 'bg-indigo-500/20 border-indigo-500/50 text-white'
                              : 'bg-slate-950/50 border-slate-800 text-slate-400 hover:text-white'
                            }`}
                        >
                          <div className="flex items-center gap-1.5 truncate">
                            <span className="truncate">{presetName}</span>
                            {isCustomPreset && (
                              <span className="px-1.5 py-0.2 text-[9px] uppercase rounded bg-purple-500/20 text-purple-300 border border-purple-500/30">
                                Custom
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            {Object.values(allColorPresets[presetName])
                              .slice(0, 5)
                              .map((hex, i) => (
                                <span
                                  key={i}
                                  className="w-2.5 h-2.5 rounded-full"
                                  style={{ backgroundColor: hex }}
                                />
                              ))}
                            {isUserSaved && (
                              <span
                                onClick={(e) => handleDeleteNamedCustomPreset(presetName, e)}
                                className="ml-1 text-slate-500 hover:text-rose-400 p-0.5"
                                title="Delete Saved Custom Preset"
                              >
                                <X className="w-3 h-3" />
                              </span>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  {/* Save Current Colors as a Named Custom Preset */}
                  <div className="pt-2 border-t border-slate-800/80 flex items-center gap-1.5">
                    <input
                      type="text"
                      value={customPresetNameInput}
                      onChange={(e) => setCustomPresetNameInput(e.target.value)}
                      placeholder="Save custom preset name..."
                      className="flex-1 px-2.5 py-1 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-purple-500"
                    />
                    <button
                      onClick={handleSaveNamedCustomPreset}
                      className="px-2.5 py-1 rounded-lg bg-purple-500/20 hover:bg-purple-500/30 text-purple-200 border border-purple-500/40 text-xs font-medium shrink-0 transition"
                      title="Save current colors as a reusable custom preset"
                    >
                      Save
                    </button>
                  </div>
                </div>

                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-2">
                  <div className="flex items-center justify-between">
                    <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Extension Color-Coding
                    </label>
                    {activePreset === 'Custom Palette' && (
                      <span className="text-[10px] text-purple-300 font-medium">
                        Editing Custom Palette
                      </span>
                    )}
                  </div>
                  <div className="space-y-1.5">
                    {(Object.keys(categoryColors) as FileCategory[]).map((cat) => (
                      <div
                        key={cat}
                        className="flex items-center justify-between text-xs py-1 px-2 rounded bg-slate-950/50"
                      >
                        <span className="capitalize text-slate-300">{cat}</span>
                        <input
                          type="color"
                          value={categoryColors[cat]}
                          onChange={(e) => handleUpdateCategoryColor(cat, e.target.value)}
                          className="w-6 h-5 rounded cursor-pointer bg-transparent border-0"
                        />
                      </div>
                    ))}
                  </div>
                </div>

                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-3">
                  <label className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    Wires & Neon Flow Engine
                  </label>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-300">All Wires Color</span>
                    <div className="flex items-center gap-1.5">
                      {['#64748b', '#38bdf8', '#a855f7', '#10b981', '#f59e0b'].map((swatch) => (
                        <button
                          key={swatch}
                          onClick={() => setWireColor(swatch)}
                          className={`w-4 h-4 rounded-full border transition ${wireColor.toLowerCase() === swatch
                              ? 'border-white scale-110'
                              : 'border-slate-700 opacity-80 hover:opacity-100'
                            }`}
                          style={{ backgroundColor: swatch }}
                          title={`Set all wires to ${swatch}`}
                        />
                      ))}
                      <input
                        type="color"
                        value={wireColor}
                        onChange={(e) => setWireColor(e.target.value)}
                        className="w-6 h-5 rounded cursor-pointer bg-transparent border-0"
                      />
                    </div>
                  </div>
                  <div className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <span className="text-slate-300">Default Wire Opacity</span>
                      <span className="text-cyan-400 font-mono">{Math.round(wireOpacity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min="0.1"
                      max="1.0"
                      step="0.05"
                      value={wireOpacity}
                      onChange={(e) => setWireOpacity(parseFloat(e.target.value))}
                      className="w-full accent-cyan-500"
                    />
                  </div>
                  <div className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <span className="text-slate-300">Neon Flow Length</span>
                      <span className="text-purple-300 font-mono">{Math.round(flowLength * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min="0.04"
                      max="0.65"
                      step="0.02"
                      value={flowLength}
                      onChange={(e) => setFlowLength(parseFloat(e.target.value))}
                      className="w-full accent-purple-500"
                    />
                  </div>
                  <div className="flex items-center justify-between text-xs pt-1 border-t border-slate-800/80">
                    <span className="text-slate-300">Show Node Labels</span>
                    <input
                      type="checkbox"
                      checked={showLabels}
                      onChange={(e) => setShowLabels(e.target.checked)}
                      className="accent-cyan-500"
                    />
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-300">Neon Wire Flow</span>
                    <input
                      type="checkbox"
                      checked={showParticles}
                      onChange={(e) => setShowParticles(e.target.checked)}
                      className="accent-cyan-500"
                    />
                  </div>
                  <div className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <span className="text-slate-300">Highlight Glow Intensity</span>
                      <span className="text-cyan-400">{glowIntensity.toFixed(1)}x</span>
                    </div>
                    <input
                      type="range"
                      min="0.5"
                      max="2.5"
                      step="0.1"
                      value={glowIntensity}
                      onChange={(e) => setGlowIntensity(parseFloat(e.target.value))}
                      className="w-full accent-cyan-500"
                    />
                  </div>
                </div>
              </div>
            )}

            {leftTab === 'filters' && (
              <div className="space-y-4">
                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-rose-300 flex items-center gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 text-rose-400" />
                      Isolate Circular Dependencies
                    </span>
                    <input
                      type="checkbox"
                      checked={onlyCircular}
                      onChange={(e) => setOnlyCircular(e.target.checked)}
                      className="accent-rose-500"
                    />
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Highlights mutually dependent modules.
                  </p>
                </div>

                <div className="bg-slate-900/70 p-3 rounded-xl border border-slate-800 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Filter by File Type
                    </span>
                    <button
                      onClick={() =>
                        setEnabledCategories(
                          new Set(Object.keys(DEFAULT_CATEGORY_COLORS) as FileCategory[])
                        )
                      }
                      className="text-[11px] text-cyan-400 hover:underline"
                    >
                      Enable All
                    </button>
                  </div>
                  <div className="space-y-1.5">
                    {(Object.keys(DEFAULT_CATEGORY_COLORS) as FileCategory[]).map((cat) => {
                      const count = nodes.filter((n) => n.category === cat).length;
                      if (count === 0) return null;
                      const checked = enabledCategories.has(cat);
                      return (
                        <label
                          key={cat}
                          className="flex items-center justify-between px-2.5 py-1.5 rounded-lg bg-slate-950/60 hover:bg-slate-900 cursor-pointer text-xs"
                        >
                          <div className="flex items-center gap-2">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => {
                                const next = new Set(enabledCategories);
                                if (checked) next.delete(cat);
                                else next.add(cat);
                                setEnabledCategories(next);
                              }}
                              className="accent-cyan-500"
                            />
                            <span
                              className="w-2.5 h-2.5 rounded-full"
                              style={{ backgroundColor: categoryColors[cat] }}
                            />
                            <span className="capitalize text-slate-200">{cat}</span>
                          </div>
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                            {count}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </div>
              </div>
            )}
          </div>
        </aside>

        {/* ---------- CENTER INTERACTIVE 2D / 3D VIEWPORT ---------- */}
        <main className="flex-1 relative bg-[#060913] overflow-hidden">
          {dimension === '2d' ? (
            <canvas
              ref={canvas2DRef}
              onMouseDown={handle2DMouseDown}
              onMouseMove={handle2DMouseMove}
              onMouseUp={handle2DMouseUp}
              onMouseLeave={handle2DMouseLeave}
              onWheel={handle2DWheel}
              className="w-full h-full block cursor-grab active:cursor-grabbing"
            />
          ) : (
            <div ref={mount3DRef} className="w-full h-full" />
          )}

          {/* Docked Edge Expand Tab for Left Panel when Collapsed */}
          {!isLeftPanelOpen && (
            <button
              onClick={() => setIsLeftPanelOpen(true)}
              className="absolute left-0 top-1/2 -translate-y-1/2 z-20 flex items-center gap-1 pl-2 pr-2.5 py-3 rounded-r-xl bg-slate-950/90 hover:bg-slate-900 text-cyan-300 border border-l-0 border-slate-800 shadow-xl backdrop-blur-md transition group"
              title="Open Interactive File Explorer"
            >
              <ChevronRight className="w-4 h-4 group-hover:translate-x-0.5 transition-transform" />
              <span className="text-[10px] font-bold uppercase tracking-wider [writing-mode:vertical-lr] rotate-180">
                Explorer
              </span>
            </button>
          )}

          {/* Docked Edge Expand Tab for Right Panel when Collapsed */}
          {!isRightPanelOpen && (
            <button
              onClick={() => setIsRightPanelOpen(true)}
              className="absolute right-0 top-1/2 -translate-y-1/2 z-20 flex items-center gap-1 pr-2 pl-2.5 py-3 rounded-l-xl bg-slate-950/90 hover:bg-slate-900 text-cyan-300 border border-r-0 border-slate-800 shadow-xl backdrop-blur-md transition group"
              title="Open Interactive AST Inspector"
            >
              <span className="text-[10px] font-bold uppercase tracking-wider [writing-mode:vertical-lr]">
                Inspector
              </span>
              <ChevronLeft className="w-4 h-4 group-hover:-translate-x-0.5 transition-transform" />
            </button>
          )}

          {/* Top-Left HUD Overlay: Telemetry & Legend */}
          <div className="absolute top-3 left-3 flex flex-col gap-2 pointer-events-none">
            <div className="flex items-center gap-3 px-3 py-1.5 rounded-lg bg-slate-950/80 border border-slate-800/80 backdrop-blur-md text-[11px] text-slate-300">
              <span className="flex items-center gap-1 text-emerald-400 font-semibold">
                <Activity className="w-3.5 h-3.5" />
                {fps} FPS
              </span>
              <span>•</span>
              <span>Mode: {dimension.toUpperCase()}</span>
              <span>•</span>
              <span className="capitalize">Layout: {layoutStrategy}</span>
              {isFlowSimulating && (
                <>
                  <span>•</span>
                  <span className="text-cyan-300 font-mono">
                    Flow: {activeFlowWireCount} visible wires
                  </span>
                </>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-950/80 border border-slate-800/80 backdrop-blur-md text-[10px] text-slate-400">
              <span className="flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-slate-400 inline-block" /> Hierarchy
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-purple-400 inline-block" /> Direct Node Hover Focus
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2.5 h-0.5 bg-rose-500 inline-block" /> Circular Dep
              </span>
            </div>
          </div>

          {/* Bottom-Center Viewport, Wire Visibility, Flow & Rotation Controls */}
          <div className="absolute bottom-4 left-1/2 -translate-x-1/2 flex flex-wrap items-center gap-2 px-3.5 py-1.5 rounded-full bg-slate-950/90 border border-slate-800/90 shadow-2xl backdrop-blur-md z-20">
            <button
              onClick={() => setHideWiresByDefault((h) => !h)}
              className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium transition ${hideWiresByDefault
                  ? 'bg-purple-500/20 text-purple-300 border border-purple-500/40'
                  : 'text-slate-300 hover:bg-slate-800'
                }`}
              title="Hide connecting wires by default and reveal only when cursor is directly on a node"
            >
              <Eye className="w-3.5 h-3.5 text-purple-400" />
              {hideWiresByDefault ? 'Direct Hover Wires' : 'All Wires'}
            </button>

            <div className="h-4 w-px bg-slate-800" />

            <button
              onClick={() => setIsFlowSimulating((f) => !f)}
              className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium transition ${isFlowSimulating
                  ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                  : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                }`}
              title="Toggle All-at-Once Import Data Flow Simulation (Frustum-Culled)"
            >
              <Sparkles className="w-3.5 h-3.5 text-cyan-400" />
              Flow
            </button>

            <div className="h-4 w-px bg-slate-800" />

            <div className="flex items-center gap-2">
              <button
                onClick={() => setIsRotating((r) => !r)}
                className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium transition ${isRotating
                    ? 'bg-purple-500/20 text-purple-300 border border-purple-500/40'
                    : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                  }`}
                title="Toggle Continuous Rotation Simulation"
              >
                <RotateCw className={`w-3.5 h-3.5 ${isRotating ? 'animate-spin text-purple-400' : ''}`} />
                Rotate
              </button>

              <div className="flex items-center gap-1.5 px-1" title="Adjust Rotation Simulation Speed">
                <input
                  type="range"
                  min="0"
                  max="4.0"
                  step="0.1"
                  value={rotationSpeed}
                  onChange={(e) => {
                    const val = parseFloat(e.target.value);
                    setRotationSpeed(val);
                    if (val > 0 && !isRotating) setIsRotating(true);
                  }}
                  className="w-16 accent-purple-500 cursor-pointer h-1"
                />
                <span className="text-[10px] font-mono text-purple-300 w-7">
                  {rotationSpeed.toFixed(1)}x
                </span>
              </div>
            </div>

            <div className="h-4 w-px bg-slate-800" />

            <button
              onClick={() => {
                if (dimension === '2d') {
                  camera2DRef.current.zoom = Math.min(4, camera2DRef.current.zoom * 1.2);
                } else {
                  orbit3DRef.current.radius = Math.max(120, orbit3DRef.current.radius * 0.82);
                }
              }}
              className="p-1.5 rounded-full text-slate-300 hover:bg-slate-800"
              title="Zoom In"
            >
              <ZoomIn className="w-4 h-4" />
            </button>
            <button
              onClick={() => {
                if (dimension === '2d') {
                  camera2DRef.current.zoom = Math.max(0.2, camera2DRef.current.zoom * 0.82);
                } else {
                  orbit3DRef.current.radius = Math.min(1500, orbit3DRef.current.radius * 1.2);
                }
              }}
              className="p-1.5 rounded-full text-slate-300 hover:bg-slate-800"
              title="Zoom Out"
            >
              <ZoomOut className="w-4 h-4" />
            </button>
            <button
              onClick={handleResetView}
              className="flex items-center gap-1 px-2.5 py-1 rounded-full text-xs text-slate-300 hover:bg-slate-800"
              title="Center & Fit Camera"
            >
              Reset
            </button>

            <div className="h-4 w-px bg-slate-800" />

            <button
              onClick={() => {
                const expandBoth = isFullScreenWorkspace;
                setIsLeftPanelOpen(expandBoth);
                setIsRightPanelOpen(expandBoth);
              }}
              className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium transition ${isFullScreenWorkspace
                  ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                  : 'text-slate-300 hover:bg-slate-800'
                }`}
              title={isFullScreenWorkspace ? 'Restore Side Panels' : 'Collapse Both Side Panels for Full-Screen View'}
            >
              {isFullScreenWorkspace ? (
                <>
                  <Minimize2 className="w-3.5 h-3.5 text-cyan-400" /> Exit Fullscreen
                </>
              ) : (
                <>
                  <Maximize2 className="w-3.5 h-3.5" /> Fullscreen
                </>
              )}
            </button>
          </div>
        </main>

        {/* ---------- RIGHT COLLAPSIBLE SIDEBAR: INTERACTIVE AST & DEPENDENCY INSPECTOR ---------- */}
        <aside
          className={`bg-slate-950/90 border-slate-800/80 flex flex-col z-20 backdrop-blur-md transition-all duration-300 ease-in-out shrink-0 ${isRightPanelOpen
              ? 'w-96 border-l opacity-100 translate-x-0'
              : 'w-0 border-l-0 opacity-0 translate-x-full pointer-events-none overflow-hidden'
            }`}
        >
          <div className="p-3.5 border-b border-slate-800/80 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-cyan-400" />
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-200">
                Interactive Node & AST Inspector
              </h2>
            </div>
            <div className="flex items-center gap-2">
              {hoveredNodeId && (
                <span className="px-2 py-0.5 text-[10px] rounded bg-purple-500/20 text-purple-300 border border-purple-500/40 animate-pulse">
                  Focus Active
                </span>
              )}
              <button
                onClick={() => setIsRightPanelOpen(false)}
                className="p-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-800 transition"
                title="Collapse AST Inspector Panel"
              >
                <PanelRightClose className="w-4 h-4" />
              </button>
            </div>
          </div>

          {inspectedNode ? (
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              <div className="p-3.5 rounded-xl bg-slate-900/90 border border-slate-800 space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span
                        className="w-3 h-3 rounded-full shrink-0"
                        style={{
                          backgroundColor: categoryColors[inspectedNode.category],
                          boxShadow: `0 0 10px ${categoryColors[inspectedNode.category]}`,
                        }}
                      />
                      <h3 className="text-sm font-bold text-white truncate">
                        {inspectedNode.name}
                      </h3>
                    </div>
                    <p className="text-[11px] text-slate-400 font-mono truncate mt-0.5">
                      {inspectedNode.path}
                    </p>
                  </div>
                  {!inspectedNode.isDirectory && (
                    <button
                      onClick={() => openCodeEditorForNode(inspectedNode)}
                      className="px-2.5 py-1 rounded-md bg-cyan-500/15 hover:bg-cyan-500/25 text-cyan-300 border border-cyan-500/30 text-[11px] font-medium shrink-0 flex items-center gap-1"
                    >
                      <Code2 className="w-3 h-3" /> Source
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-3 gap-2 pt-1">
                  <div className="bg-slate-950/70 px-2.5 py-1.5 rounded-lg border border-slate-800/80">
                    <div className="text-[10px] text-slate-500">Category</div>
                    <div className="text-xs font-semibold text-slate-200 capitalize">
                      {inspectedNode.category}
                    </div>
                  </div>
                  <div className="bg-slate-950/70 px-2.5 py-1.5 rounded-lg border border-slate-800/80">
                    <div className="text-[10px] text-slate-500">Lines (LOC)</div>
                    <div className="text-xs font-semibold text-slate-200">
                      {inspectedNode.linesOfCode}
                    </div>
                  </div>
                  <div className="bg-slate-950/70 px-2.5 py-1.5 rounded-lg border border-slate-800/80">
                    <div className="text-[10px] text-slate-500">Size</div>
                    <div className="text-xs font-semibold text-slate-200">
                      {(inspectedNode.size / 1024).toFixed(2)} KB
                    </div>
                  </div>
                </div>
              </div>

              {!inspectedNode.isDirectory && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h4 className="text-[11px] font-bold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                      <Code2 className="w-3.5 h-3.5 text-indigo-400" />
                      Exported API Symbols ({inspectedNode.exports.length})
                    </h4>
                  </div>
                  {inspectedNode.exports.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {inspectedNode.exports.map((sym, i) => (
                        <span
                          key={i}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-mono bg-slate-900 border border-slate-800 text-slate-200"
                        >
                          <span
                            className={`text-[9px] uppercase px-1 rounded font-sans font-bold ${sym.kind === 'component'
                                ? 'bg-sky-500/20 text-sky-300'
                                : sym.kind === 'class'
                                  ? 'bg-amber-500/20 text-amber-300'
                                  : sym.kind === 'function'
                                    ? 'bg-emerald-500/20 text-emerald-300'
                                    : 'bg-purple-500/20 text-purple-300'
                              }`}
                          >
                            {sym.kind}
                          </span>
                          {sym.name}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-500 italic">
                      No explicit exports detected in this file.
                    </p>
                  )}
                </div>
              )}

              {!inspectedNode.isDirectory && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-bold uppercase tracking-wider text-cyan-400 flex items-center gap-1.5">
                    <ArrowUpRight className="w-3.5 h-3.5" />
                    Imports From / Dependencies ({connectionHighlight.outgoingDeps.length})
                  </h4>
                  {connectionHighlight.outgoingDeps.length > 0 ? (
                    <div className="space-y-2">
                      {connectionHighlight.outgoingDeps.map((dep, idx) => (
                        <div
                          key={idx}
                          onClick={() => focusOnNode(dep.targetNode)}
                          className="p-2.5 rounded-xl bg-slate-900/80 hover:bg-slate-900 border border-cyan-500/30 cursor-pointer transition space-y-1.5"
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-semibold text-cyan-200 truncate">
                              {dep.targetNode.path}
                            </span>
                            {dep.isCircular && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-500/40">
                                Circular
                              </span>
                            )}
                          </div>
                          <div className="flex flex-wrap gap-1">
                            {dep.symbols.map((sym, sIdx) => (
                              <span
                                key={sIdx}
                                className="px-2 py-0.5 rounded text-[11px] font-mono bg-cyan-950/80 text-cyan-300 border border-cyan-500/30"
                              >
                                {sym}
                              </span>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-500 italic">
                      Zero local module imports. Leaf dependency node.
                    </p>
                  )}
                </div>
              )}

              {!inspectedNode.isDirectory && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-bold uppercase tracking-wider text-emerald-400 flex items-center gap-1.5">
                    <ArrowDownLeft className="w-3.5 h-3.5" />
                    Imported By / Dependents ({connectionHighlight.incomingDeps.length})
                  </h4>
                  {connectionHighlight.incomingDeps.length > 0 ? (
                    <div className="space-y-2">
                      {connectionHighlight.incomingDeps.map((dep, idx) => (
                        <div
                          key={idx}
                          onClick={() => focusOnNode(dep.sourceNode)}
                          className="p-2.5 rounded-xl bg-slate-900/80 hover:bg-slate-900 border border-emerald-500/30 cursor-pointer transition space-y-1.5"
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-semibold text-emerald-200 truncate">
                              {dep.sourceNode.path}
                            </span>
                            {dep.isCircular && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-500/40">
                                Circular
                              </span>
                            )}
                          </div>
                          <div className="text-[10px] text-slate-400">Consumes shared symbols:</div>
                          <div className="flex flex-wrap gap-1">
                            {dep.symbols.map((sym, sIdx) => (
                              <span
                                key={sIdx}
                                className="px-2 py-0.5 rounded text-[11px] font-mono bg-emerald-950/80 text-emerald-300 border border-emerald-500/30"
                              >
                                {sym}
                              </span>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-500 italic">
                      Not imported by any other local file (Entrypoint or standalone file).
                    </p>
                  )}
                </div>
              )}

              {!inspectedNode.isDirectory && inspectedNode.externalImports.length > 0 && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-bold uppercase tracking-wider text-purple-400 flex items-center gap-1.5">
                    <ExternalLink className="w-3.5 h-3.5" />
                    External / Stdlib Packages ({inspectedNode.externalImports.length})
                  </h4>
                  <div className="flex flex-wrap gap-1.5">
                    {inspectedNode.externalImports.map((pkg, i) => (
                      <span
                        key={i}
                        className="px-2 py-0.5 rounded-md text-[11px] font-mono bg-purple-950/60 text-purple-200 border border-purple-500/30"
                      >
                        {pkg}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {inspectedNode.isDirectory && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
                    <Folder className="w-3.5 h-3.5" />
                    Direct Directory Contents ({connectionHighlight.childNodes.length})
                  </h4>
                  <div className="space-y-1">
                    {connectionHighlight.childNodes.map((child) => (
                      <div
                        key={child.id}
                        onClick={() => focusOnNode(child)}
                        className="flex items-center justify-between px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-xs cursor-pointer"
                      >
                        <span className="text-slate-200 truncate">{child.name}</span>
                        <span className="text-[10px] text-slate-400 uppercase">
                          {child.category}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {!inspectedNode.isDirectory && inspectedNode.content && (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <h4 className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
                      Source Code Preview
                    </h4>
                    <button
                      onClick={() => openCodeEditorForNode(inspectedNode)}
                      className="text-[11px] text-cyan-400 hover:underline"
                    >
                      Live Edit AST
                    </button>
                  </div>
                  <pre className="p-3 rounded-xl bg-slate-950 border border-slate-800 text-[11px] font-mono text-slate-300 overflow-x-auto max-h-56 leading-relaxed">
                    {inspectedNode.content}
                  </pre>
                </div>
              )}
            </div>
          ) : (
            <div className="flex-1 flex flex-col items-center justify-center p-6 text-center text-slate-500">
              <Eye className="w-8 h-8 mb-2 text-slate-600" />
              <p className="text-xs font-medium text-slate-300">
                Hover or click any file node in the graph
              </p>
              <p className="text-[11px] mt-1">
                Inspect shared functions, classes, and imports while isolating its direct dependency subgraph.
              </p>
            </div>
          )}
        </aside>
      </div>

      {/* ==================== LIVE SOURCE & AST DEPENDENCY EDITOR MODAL ==================== */}
      {isCodeModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-6">
          <div className="w-full max-w-3xl bg-slate-900 border border-slate-700 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="flex items-center justify-between px-5 py-3.5 bg-slate-950 border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <Code2 className="w-5 h-5 text-cyan-400" />
                <div>
                  <h3 className="text-sm font-bold text-white">
                    Live Source Code & Dependency AST Editor
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Modify imports or exported functions/classes below to dynamically re-wire the graph
                  </p>
                </div>
              </div>
              <button
                onClick={() => setIsCodeModalOpen(false)}
                className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 flex-1 flex flex-col gap-3 overflow-hidden">
              <div className="flex items-center gap-2 text-xs">
                <span className="text-slate-400 font-medium">File Path:</span>
                <input
                  type="text"
                  value={editingFilePath}
                  onChange={(e) => setEditingFilePath(e.target.value)}
                  className="flex-1 px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 font-mono text-cyan-300 text-xs focus:outline-none focus:border-cyan-500"
                />
              </div>

              <textarea
                value={editingFileContent}
                onChange={(e) => setEditingFileContent(e.target.value)}
                rows={16}
                spellCheck={false}
                className="w-full flex-1 p-4 rounded-xl bg-slate-950 border border-slate-800 font-mono text-xs text-slate-100 leading-relaxed focus:outline-none focus:border-cyan-500 resize-none"
              />
            </div>

            <div className="flex items-center justify-between px-5 py-3 bg-slate-950 border-t border-slate-800">
              <span className="text-[11px] text-slate-400">
                Supports ES6 <code className="text-cyan-300">import / export</code>, Python{' '}
                <code className="text-cyan-300">from ... import</code>, and CSS{' '}
                <code className="text-cyan-300">@import</code>
              </span>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setIsCodeModalOpen(false)}
                  className="px-4 py-1.5 rounded-lg text-xs font-medium text-slate-300 hover:bg-slate-800"
                >
                  Cancel
                </button>
                <button
                  onClick={handleSaveEditedFile}
                  className="px-4 py-1.5 rounded-lg text-xs font-semibold bg-cyan-500 hover:bg-cyan-400 text-slate-950 shadow-lg shadow-cyan-500/20"
                >
                  Save & Re-Parse AST
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ==================== HOW TO USE & INTEGRATION GUIDE MODAL ==================== */}
      {isHelpModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-6">
          <div className="w-full max-w-3xl bg-slate-900 border border-slate-700 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
            <div className="flex items-center justify-between px-5 py-3.5 bg-slate-950 border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <Terminal className="w-5 h-5 text-indigo-400" />
                <div>
                  <h3 className="text-sm font-bold text-white">
                    Quick Start & Project Integration Guide
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    How to explore right now in the preview or embed into your own React / Next.js / Vite app
                  </p>
                </div>
              </div>
              <button
                onClick={() => setIsHelpModalOpen(false)}
                className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-5 overflow-y-auto space-y-5 text-xs text-slate-300 leading-relaxed">
              <div className="space-y-2">
                <h4 className="text-xs font-bold uppercase tracking-wider text-cyan-400">
                  1. Mounting Your Real Codebase
                </h4>
                <p className="text-slate-400">
                  Click the <span className="text-cyan-300 font-semibold">"Mount Folder"</span> button in the top header (or inside the top-right PFP Settings Menu), or drag and drop any project folder directly onto the viewport.
                </p>
              </div>

              <div className="space-y-2.5">
                <h4 className="text-xs font-bold uppercase tracking-wider text-indigo-400">
                  2. Using with Python or Multi-Language Repositories
                </h4>
                <div className="p-3 rounded-xl bg-emerald-950/30 border border-emerald-500/30 space-y-1">
                  <div className="font-semibold text-emerald-300">
                    Option A: Zero Setup (Use Right Here in Preview)
                  </div>
                  <p className="text-slate-300">
                    Click <span className="text-cyan-300 font-semibold">"Mount Folder"</span> and select your local folder. It scans all your <code className="text-cyan-300">.py</code>, <code className="text-cyan-300">.ts</code>, and <code className="text-cyan-300">.tsx</code> files and graphs their connections immediately.
                  </p>
                </div>

                <div className="space-y-2 pt-1">
                  <div className="font-semibold text-white">
                    Option B: Run Locally in Your Root Directory
                  </div>
                  <pre className="p-3 rounded-xl bg-slate-950 border border-slate-800 font-mono text-[11px] text-cyan-300 overflow-x-auto">
                    npm install -D vite @vitejs/plugin-react react react-dom @types/react @types/react-dom three @types/three lucide-react
                  </pre>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end px-5 py-3 bg-slate-950 border-t border-slate-800">
              <button
                onClick={() => setIsHelpModalOpen(false)}
                className="px-4 py-1.5 rounded-lg text-xs font-semibold bg-cyan-500 hover:bg-cyan-400 text-slate-950"
              >
                Got It
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <div className="w-screen h-screen overflow-hidden bg-[#060913]">
      <ProjectGraphVisualizer />
    </div>
  );
}
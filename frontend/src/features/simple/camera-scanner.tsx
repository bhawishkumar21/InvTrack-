/**
 * The live camera barcode scanner shared by the Scan Product page and the product form's
 * barcode section: one hook (camera, reading loop, duplicate-scan gate) and its preview. The
 * reading rules (confirmation, enhancement passes, thresholds) live in lib/scanner and are the
 * same everywhere.
 */
import { Camera, CameraOff, Info, Loader2, RefreshCw, ScanEye, SwitchCamera } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import {
  CAMERA_HELP,
  type CameraProblem,
  cameraProblem,
  cameraSupport,
  createFrameReader,
  createScanGate,
  enableAutofocus,
  FORMAT_LABELS,
  loadDetector,
  loadNativeDetector,
  runScanLoop,
  SCAN_FORMATS,
  stopStream,
  videoConstraints,
} from '@/lib/scanner'

export type CameraState = { state: 'off' } | { state: 'starting' } | { state: 'on' } | { state: 'problem'; problem: CameraProblem; detail?: string }
export interface CameraInfo {
  width: number
  height: number
  fps: number
  autofocus: boolean
  native: boolean
  /** Fixed focus and at most 1280×720: small barcodes are often physically unreadable. */
  limited: boolean
  /** Front-facing camera: the preview is mirrored so moving the product feels natural. */
  mirrored: boolean
}

/** A barcode-like pattern has been in view this long without being decoded: say so. */
const UNREADABLE_AFTER_MS = 2500

/** Consecutive decode errors after which the reader is considered broken (about 2 seconds). */
const MAX_DECODE_ERRORS = 20

export const log = (msg: string, ...rest: unknown[]) => console.info(`[scanner] ${msg}`, ...rest)

export /**
 * Live camera preview that reads barcodes continuously. Each accepted code goes to `onCode`,
 * which says what happens next: 'stop' (product found: camera off), 'block' (no such product:
 * keep scanning but ignore this code) or 'retry' (lookup failed: the same code may be tried
 * again after the gate's cooldown).
 */
function useCameraScanner(onCode: (code: string, format: string) => Promise<'stop' | 'block' | 'retry'>) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const [gate] = useState(createScanGate)
  const onCodeRef = useRef(onCode)
  const [camera, setCamera] = useState<CameraState>({ state: 'off' })
  const [info, setInfo] = useState<CameraInfo | null>(null)
  const [unreadable, setUnreadable] = useState(false)
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [deviceId, setDeviceId] = useState<string | undefined>(undefined)

  useEffect(() => {
    onCodeRef.current = onCode
  }, [onCode])

  const stop = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    stopStream(streamRef.current)
    streamRef.current = null
    if (videoRef.current) videoRef.current.srcObject = null
  }, [])

  const start = useCallback(
    async (wanted?: string) => {
      stop()
      gate.reset()
      setInfo(null)
      setUnreadable(false)
      const unsupported = cameraSupport({ secure: window.isSecureContext, mediaDevices: navigator.mediaDevices })
      if (unsupported) {
        setCamera({ state: 'problem', problem: unsupported })
        return
      }
      setCamera({ state: 'starting' })
      const abort = new AbortController()
      abortRef.current = abort
      // Load the readers while the camera starts.
      const readers = Promise.all([loadDetector(), loadNativeDetector()])
      readers.catch(() => {}) // handled below
      let video: HTMLVideoElement | null = null
      let autofocus: string[] = []
      let limited = false
      let mirrored = false
      try {
        // Asks for permission (the browser shows its prompt the first time).
        const stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraints(wanted), audio: false })
        if (abort.signal.aborted) return stopStream(stream)
        streamRef.current = stream
        // Read the preview element only now: in a dialog it is mounted a moment AFTER the
        // effect that starts the camera runs (portal), so reading it earlier found nothing and
        // the camera stopped again while the dialog kept saying "Starting camera…".
        video = videoRef.current
        if (!video) {
          stop()
          log('camera preview element missing')
          setCamera({ state: 'problem', problem: 'failed', detail: 'The camera preview was not ready. Press “Try again”.' })
          return
        }
        const track = stream.getVideoTracks()[0]
        autofocus = await enableAutofocus(track)
        video.srcObject = stream
        await video.play()
        const caps = (track?.getCapabilities?.() ?? {}) as MediaTrackCapabilities & { focusMode?: string[] }
        const canFocus = (caps.focusMode ?? []).some((m) => m === 'continuous' || m === 'single-shot' || m === 'auto')
        limited = !canFocus && (caps.width?.max ?? video.videoWidth) <= 1280
        mirrored = track?.getSettings().facingMode !== 'environment'
        log(`camera "${track?.label ?? '?'}" ${video.videoWidth}×${video.videoHeight}${canFocus ? '' : ', fixed focus'}`, { autofocus, settings: track?.getSettings(), capabilities: caps })
      } catch (err) {
        stop()
        log('camera failed to start', err)
        setCamera({ state: 'problem', problem: cameraProblem(err) })
        return
      }
      let zxing, native
      try {
        ;[zxing, native] = await readers
      } catch (err) {
        stop()
        console.error('[scanner] barcode reader failed to load', err)
        setCamera({ state: 'problem', problem: 'reader', detail: err instanceof Error ? err.message : String(err) })
        return
      }
      if (abort.signal.aborted) return
      log(native ? 'using the browser’s barcode detector and zxing' : 'using zxing (WebAssembly)')
      setCamera({ state: 'on' })
      navigator.mediaDevices
        .enumerateDevices()
        .then((all) => setDevices(all.filter((d) => d.kind === 'videoinput')))
        .catch(() => setDevices([]))

      const reader = createFrameReader(video, zxing, native)
      // Opt-in diagnostics: localStorage['invtrack.scanner.debug'] = '1' logs every read (accepted or not).
      const logEveryRead = (() => {
        try {
          return localStorage.getItem('invtrack.scanner.debug') === '1'
        } catch {
          return false
        }
      })()
      const t0 = performance.now()
      let errors = 0
      let frames = 0
      let since = performance.now()
      let seenSince: number | null = null
      // Timing summary for the console every 5 seconds (diagnostics).
      const timing = { n: 0, grab: 0, prep: 0, decode: 0, since: performance.now() }
      void runScanLoop({
        detector: { detect: () => reader.detect() },
        source: video,
        gate,
        signal: abort.signal,
        isReady: () => video.readyState >= 2 && video.videoWidth > 0,
        onFrame: (found) => {
          if (logEveryRead && found.length) log(`t=${Math.round(performance.now() - t0)} ms pass "${reader.last?.pass}": ${found.map((b) => b.rawValue).join(', ')}`)
          errors = 0
          frames++
          const now = performance.now()
          const l = reader.last
          if (l) {
            timing.n++
            timing.grab += l.grabMs
            timing.prep += l.prepMs
            timing.decode += l.decodeMs
          }
          if (now - timing.since >= 5000 && timing.n) {
            const avg = (v: number) => Math.round(v / timing.n)
            log(`${((timing.n * 1000) / (now - timing.since)).toFixed(1)} frames/s; per frame: grab ${avg(timing.grab)} ms, prepare ${avg(timing.prep)} ms, decode ${avg(timing.decode)} ms`)
            Object.assign(timing, { n: 0, grab: 0, prep: 0, decode: 0, since: now })
          }
          // A barcode-like pattern that stays in view without being decoded: tell the user.
          const p = reader.presence
          if (p && now - p.at < 1200) seenSince ??= p.at
          else seenSince = null
          const notReadable = seenSince !== null && now - seenSince >= UNREADABLE_AFTER_MS
          setUnreadable((was) => {
            if (notReadable && !was) log(`barcode-like pattern (~${p?.widthPx} px wide) in view for ${Math.round(now - (seenSince ?? now))} ms but not decoded`)
            return notReadable
          })
          if (now - since >= 1000) {
            setInfo({ width: video.videoWidth, height: video.videoHeight, fps: Math.round((frames * 1000) / (now - since)), autofocus: autofocus.includes('focusMode'), native: !!native, limited, mirrored })
            frames = 0
            since = now
          }
        },
        onError: (err) => {
          errors++
          // Never silent: the first failure and every 25th are logged with the real error.
          if (errors === 1 || errors % 25 === 0) console.warn(`[scanner] frame could not be decoded (${errors} in a row, pass "${reader.last?.pass ?? '?'}")`, err)
          if (errors >= MAX_DECODE_ERRORS) {
            stop()
            setCamera({ state: 'problem', problem: 'reader', detail: err instanceof Error ? `${err.name}: ${err.message}` : String(err) })
          }
        },
        onCode: (code, format) => {
          log(`read "${code}" (${FORMAT_LABELS[format] ?? format}) with pass "${reader.last?.pass}" in ${Math.round(reader.last?.ms ?? 0)} ms`)
          void onCodeRef.current(code, format).then((next) => {
            if (abort.signal.aborted) return
            if (next === 'stop') {
              stop()
              setCamera({ state: 'off' })
              return
            }
            if (next === 'block') gate.block(code)
            gate.release()
          })
        },
      })
    },
    [gate, stop],
  )

  // Leaving the page, or hiding the tab, always turns the camera off.
  useEffect(() => {
    const onHide = () => {
      if (document.hidden && streamRef.current) {
        stop()
        setCamera({ state: 'off' })
      }
    }
    document.addEventListener('visibilitychange', onHide)
    return () => {
      document.removeEventListener('visibilitychange', onHide)
      stop()
    }
  }, [stop])

  const switchCamera = useCallback(() => {
    if (devices.length < 2) return
    const current = streamRef.current?.getVideoTracks()[0]?.getSettings().deviceId ?? deviceId
    const i = devices.findIndex((d) => d.deviceId === current)
    const next = devices[(i + 1) % devices.length].deviceId
    setDeviceId(next)
    void start(next)
  }, [devices, deviceId, start])

  const turnOff = useCallback(() => {
    stop()
    setCamera({ state: 'off' })
  }, [stop])

  const startCurrent = useCallback(() => start(deviceId), [start, deviceId])
  const resetGate = useCallback(() => gate.reset(), [gate])
  return { videoRef, camera, info, unreadable, start: startCurrent, stop: turnOff, canSwitch: devices.length > 1, switchCamera, resetGate }
}

export type CameraScanner = ReturnType<typeof useCameraScanner>

/** Camera preview, scanning status, camera problems and the start / stop / switch buttons. */
export function CameraScannerView({ cam, busy, onStart }: { cam: CameraScanner; busy: boolean; onStart?: () => void }) {
  const { videoRef } = cam
  const problem = cam.camera.state === 'problem' ? CAMERA_HELP[cam.camera.problem] : null
  const showVideo = cam.camera.state === 'starting' || cam.camera.state === 'on'
  return (
    <>
      <div className={`relative aspect-video overflow-hidden rounded-md bg-black ${showVideo ? '' : 'hidden'}`}>
        {/* Mirrored for a front-facing camera (display only: the decoder reads the real image). */}
        <video ref={videoRef} className={`size-full object-cover ${cam.info?.mirrored ? '-scale-x-100' : ''}`} muted playsInline aria-label="Camera preview" />
        {/* The decoder concentrates on this area (80% × 50% of the frame). */}
        <div className={`pointer-events-none absolute inset-x-[10%] inset-y-[25%] rounded-md border-2 shadow-[0_0_0_9999px_rgba(0,0,0,0.25)] ${cam.unreadable ? 'border-amber-400' : 'border-white/80'}`}>
          {cam.camera.state === 'on' && !busy ? <div className="absolute inset-x-2 top-1/2 h-0.5 animate-pulse rounded bg-red-500/80" /> : null}
        </div>
        {cam.camera.state === 'starting' ? (
          <div className="absolute inset-0 flex items-center justify-center gap-2 text-sm text-white"><Loader2 className="size-4 animate-spin" /> Starting camera…</div>
        ) : null}
      </div>
      {cam.camera.state === 'on' ? (
        <div className="flex flex-col gap-1 text-sm">
          <p className="flex items-center gap-2 font-medium" aria-live="polite">
            <span className="relative flex size-2.5"><span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald-500 opacity-75" /><span className="relative inline-flex size-2.5 rounded-full bg-emerald-500" /></span>
            {busy ? 'Barcode read — looking it up…' : 'Scanning — hold the barcode inside the frame'}
          </p>
          <p className="text-muted-foreground">
            Hold the barcode flat and still inside the frame, bars upright, in good light. It must look sharp in the preview, and the bigger it appears the better.
          </p>
          {cam.unreadable ? (
            <div role="status" className="flex gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
              <ScanEye className="mt-0.5 size-4 shrink-0 text-amber-600" />
              <p>
                <span className="font-medium">A barcode is in view but cannot be read.</span>{' '}
                <span className="text-muted-foreground">It is too small or out of focus for this camera. Hold it steady and a little closer; if it turns blurry, back off slightly. If it still does not read, type the code or use a USB barcode scanner.</span>
              </p>
            </div>
          ) : null}
          {cam.info?.limited ? (
            <p className="flex gap-2 text-xs text-muted-foreground">
              <Info className="mt-0.5 size-3.5 shrink-0" />
              This camera has a fixed focus and at most 1280×720 pixels. It reads large barcodes, but small ones (for example on small bottles) are often impossible for it to read. A phone camera with autofocus or a USB barcode scanner works much better.
            </p>
          ) : null}
          {cam.info ? (
            <p className="text-xs text-muted-foreground">
              Camera {cam.info.width}×{cam.info.height} · {cam.info.fps} frames/s checked{cam.info.autofocus ? ' · autofocus on' : ''}{cam.info.native ? ' · built-in detector' : ''}
            </p>
          ) : null}
        </div>
      ) : null}
      {problem ? (
        <div role="alert" className="flex gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm">
          <CameraOff className="mt-0.5 size-4 shrink-0 text-destructive" />
          <div>
            <p className="font-medium">{problem.title}</p>
            <p className="text-muted-foreground">{problem.text}</p>
            {cam.camera.state === 'problem' && cam.camera.detail ? <p className="mt-1 font-mono text-xs text-muted-foreground">Error: {cam.camera.detail}</p> : null}
          </div>
        </div>
      ) : null}
      {!showVideo && !problem ? (
        <p className="text-sm text-muted-foreground">
          Reads {SCAN_FORMATS.map((f) => FORMAT_LABELS[f]).join(', ')}. Your browser asks for permission to use the camera the first time.
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {showVideo ? (
          <>
            <Button type="button" variant="outline" onClick={cam.stop}><CameraOff /> Stop camera</Button>
            {cam.canSwitch ? <Button type="button" variant="outline" onClick={cam.switchCamera}><SwitchCamera /> Switch camera</Button> : null}
          </>
        ) : cam.camera.state === 'problem' && cam.camera.problem === 'insecure' ? null : (
          <Button type="button" onClick={onStart ?? (() => void cam.start())}>
            {cam.camera.state === 'problem' ? <RefreshCw /> : <Camera />} {cam.camera.state === 'problem' ? 'Try again' : 'Start camera'}
          </Button>
        )}
      </div>
    </>
  )
}

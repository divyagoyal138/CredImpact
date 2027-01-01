'use client'

import { useState, useRef, useEffect, useCallback } from 'react'

type InputMode = 'normal' | 'voice'
type RecordingState = 'idle' | 'starting' | 'recording' | 'paused'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  readonly isFinal: boolean
  readonly length: number
  [index: number]: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionResultListLike {
  readonly length: number
  [index: number]: SpeechRecognitionResultLike
}

interface SpeechRecognitionEventLike {
  readonly resultIndex: number
  readonly results: SpeechRecognitionResultListLike
}

interface SpeechRecognitionErrorEventLike {
  readonly error: string
  readonly message?: string
}

interface SpeechRecognitionLike {
  continuous: boolean
  interimResults: boolean
  maxAlternatives: number
  lang: string
  onstart: (() => void) | null
  onaudiostart: (() => void) | null
  onspeechstart: (() => void) | null
  onresult: ((event: SpeechRecognitionEventLike) => void) | null
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike

function getSpeechRecognitionConstructor(): SpeechRecognitionConstructor | null {
  if (typeof window === 'undefined') return null
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructor
    webkitSpeechRecognition?: SpeechRecognitionConstructor
  }
  return win.SpeechRecognition || win.webkitSpeechRecognition || null
}

function appendTranscript(currentValue: string, addition: string, maxLength?: number): string {
  const cleaned = addition.trim()
  if (!cleaned) return currentValue
  const needsSpace = currentValue.length > 0 && !/\s$/.test(currentValue)
  const nextValue = `${currentValue}${needsSpace ? ' ' : ''}${cleaned}`
  if (typeof maxLength === 'number' && maxLength >= 0) {
    return nextValue.slice(0, maxLength)
  }
  return nextValue
}

function stopStreamTracks(stream: MediaStream | null) {
  if (!stream) return
  stream.getTracks().forEach((track) => {
    try {
      track.stop()
    } catch {
      // Ignore cleanup errors
    }
  })
}

function mapMediaError(error: unknown): string {
  const errName = (error as { name?: string })?.name || ''
  if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError') {
    return 'Microphone permission was denied. Click the lock/tune icon in your browser address bar, set Microphone to Allow, and try again.'
  }
  if (errName === 'NotFoundError' || errName === 'DevicesNotFoundError') {
    return 'No microphone was found on this device. Connect a microphone and try again.'
  }
  if (errName === 'NotReadableError' || errName === 'TrackStartError') {
    return 'Your microphone is already in use by another app or could not be opened. Close other mic apps and try again.'
  }
  if (errName === 'SecurityError') {
    return 'Microphone access requires HTTPS or http://localhost.'
  }
  return `Could not access your microphone (${errName || 'unknown error'}). Check browser permissions and try again.`
}

function mapSpeechError(code: string): { message: string; fatal: boolean; isHint?: boolean } {
  switch (code) {
    case 'not-allowed':
    case 'service-not-allowed':
      return {
        message: 'Speech recognition permission was denied. Allow microphone access in your browser site settings (and ensure you are using HTTPS or localhost).',
        fatal: true,
      }
    case 'audio-capture':
      return {
        message: 'No microphone audio could be captured. Check that a working microphone is selected as your default input device.',
        fatal: true,
      }
    case 'no-speech':
      return {
        message: 'Still listening — no speech detected yet. Speak closer to your microphone.',
        fatal: false,
        isHint: true,
      }
    case 'network':
      return {
        message: 'Speech recognition service could not be reached. Check your internet connection. (Note: Brave blocks Chrome speech servers by default; try Google Chrome or Microsoft Edge.)',
        fatal: true,
      }
    case 'language-not-supported':
      return {
        message: 'Selected speech language is not supported by this browser.',
        fatal: true,
      }
    case 'aborted':
      return { message: '', fatal: false }
    default:
      return {
        message: `Voice recognition error (${code || 'unknown'}). Please try again.`,
        fatal: true,
      }
  }
}

export interface VoiceTextareaProps {
  id?: string
  name?: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  rows?: number
  required?: boolean
  disabled?: boolean
  maxLength?: number
  ariaLabel?: string
  className?: string
  containerClassName?: string
  lang?: string
  compact?: boolean
}

export default function VoiceTextarea({
  id,
  name,
  value,
  onChange,
  placeholder,
  rows = 4,
  required,
  disabled,
  maxLength,
  ariaLabel,
  className,
  containerClassName,
  lang = 'en-US',
  compact = false,
}: VoiceTextareaProps) {
  const [mode, setMode] = useState<InputMode>('normal')
  const [recordingState, setRecordingState] = useState<RecordingState>('idle')
  const [interimTranscript, setInterimTranscript] = useState('')
  const [statusMessage, setStatusMessage] = useState('')
  const [error, setError] = useState('')
  const [isSupported, setIsSupported] = useState<boolean | null>(null)
  const [isSecure, setIsSecure] = useState(true)
  const [isRequestingMic, setIsRequestingMic] = useState(false)

  const valueRef = useRef(value)
  const onChangeRef = useRef(onChange)
  const maxLengthRef = useRef(maxLength)
  const modeRef = useRef<InputMode>('normal')
  const isMountedRef = useRef(true)
  const recordingStateRef = useRef<RecordingState>('idle')
  const shouldKeepListeningRef = useRef(false)
  const fatalErrorRef = useRef(false)
  const interimRef = useRef('')
  const restartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const restartCountRef = useRef(0)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  const micPermissionGrantedRef = useRef(false)

  useEffect(() => {
    isMountedRef.current = true
    return () => {
      isMountedRef.current = false
    }
  }, [])

  useEffect(() => {
    modeRef.current = mode
  }, [mode])

  useEffect(() => {
    valueRef.current = value
  }, [value])

  useEffect(() => {
    onChangeRef.current = onChange
  }, [onChange])

  useEffect(() => {
    maxLengthRef.current = maxLength
  }, [maxLength])

  useEffect(() => {
    const hasSpeech = Boolean(getSpeechRecognitionConstructor())
    setIsSupported(hasSpeech)
    if (typeof window !== 'undefined') {
      setIsSecure(window.isSecureContext)
    }
  }, [])

  const clearRestartTimer = useCallback(() => {
    if (restartTimerRef.current) {
      clearTimeout(restartTimerRef.current)
      restartTimerRef.current = null
    }
  }, [])

  // Commit any unfinalized interim speech into the textarea so nothing is lost on Pause/Stop/end
  const flushInterimTranscript = useCallback(() => {
    const pending = interimRef.current.trim()
    if (!pending) return
    interimRef.current = ''
    setInterimTranscript('')
    const updated = appendTranscript(valueRef.current, pending, maxLengthRef.current)
    valueRef.current = updated
    onChangeRef.current(updated)
  }, [])

  const destroyRecognitionInstance = useCallback((abort = false) => {
    const recognition = recognitionRef.current
    if (!recognition) return
    recognition.onstart = null
    recognition.onaudiostart = null
    recognition.onspeechstart = null
    recognition.onresult = null
    recognition.onerror = null
    recognition.onend = null
    recognitionRef.current = null
    try {
      if (abort) {
        recognition.abort()
      } else {
        recognition.stop()
      }
    } catch {
      // Recognition may already be stopped
    }
  }, [])

  const stopSession = useCallback(
    (nextState: RecordingState = 'idle', options?: { abort?: boolean; flush?: boolean }) => {
      const abort = options?.abort ?? false
      const flush = options?.flush ?? true

      shouldKeepListeningRef.current = false
      clearRestartTimer()
      recordingStateRef.current = nextState

      if (flush) {
        flushInterimTranscript()
      } else {
        interimRef.current = ''
        setInterimTranscript('')
      }

      destroyRecognitionInstance(abort)

      if (isMountedRef.current) {
        setRecordingState(nextState)
        setStatusMessage(
          nextState === 'paused' ? 'Paused. Edit text below or click Resume.' : ''
        )
      }
    },
    [clearRestartTimer, flushInterimTranscript, destroyRecognitionInstance]
  )

  useEffect(() => {
    return () => {
      shouldKeepListeningRef.current = false
      clearRestartTimer()
      recordingStateRef.current = 'idle'
      destroyRecognitionInstance(true)
    }
  }, [clearRestartTimer, destroyRecognitionInstance])

  useEffect(() => {
    if (disabled && recordingStateRef.current !== 'idle') {
      stopSession('idle', { abort: true, flush: true })
    }
  }, [disabled, stopSession])

  const createAndStartRecognition = useCallback(() => {
    const SpeechCtor = getSpeechRecognitionConstructor()
    if (!SpeechCtor || !isMountedRef.current || !shouldKeepListeningRef.current) {
      return
    }

    // Always tear down any prior instance before creating a fresh one
    destroyRecognitionInstance(true)

    const recognition = new SpeechCtor()
    recognition.continuous = true
    recognition.interimResults = true
    recognition.maxAlternatives = 1
    recognition.lang = lang

    recognition.onstart = () => {
      if (!isMountedRef.current || recognitionRef.current !== recognition) return
      restartCountRef.current = 0
      recordingStateRef.current = 'recording'
      setRecordingState('recording')
      setStatusMessage('Listening — speak clearly into your microphone.')
    }

    recognition.onaudiostart = () => {
      if (!isMountedRef.current || recognitionRef.current !== recognition) return
      setStatusMessage('Microphone active — listening...')
    }

    recognition.onspeechstart = () => {
      if (!isMountedRef.current || recognitionRef.current !== recognition) return
      setError('')
      setStatusMessage('Hearing speech...')
    }

    recognition.onresult = (event: SpeechRecognitionEventLike) => {
      if (!isMountedRef.current || recognitionRef.current !== recognition) return

      let finalChunk = ''
      let interimChunk = ''

      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i]
        const transcript = result?.[0]?.transcript || ''
        if (result.isFinal) {
          finalChunk += transcript
        } else {
          interimChunk += transcript
        }
      }

      if (finalChunk.trim()) {
        setError('')
        const updated = appendTranscript(valueRef.current, finalChunk, maxLengthRef.current)
        valueRef.current = updated
        onChangeRef.current(updated)
      }

      const cleanInterim = interimChunk.trim()
      interimRef.current = cleanInterim
      setInterimTranscript(cleanInterim)
      if (cleanInterim) {
        setError('')
        setStatusMessage('Transcribing live...')
      }
    }

    recognition.onerror = (event: SpeechRecognitionErrorEventLike) => {
      if (!isMountedRef.current || recognitionRef.current !== recognition) return
      const mapped = mapSpeechError(event.error)
      if (mapped.fatal) {
        fatalErrorRef.current = true
        setError(mapped.message)
        stopSession('idle', { abort: true, flush: true })
        return
      }
      if (mapped.isHint) {
        setStatusMessage(mapped.message)
      } else if (mapped.message) {
        setError(mapped.message)
      }
    }

    recognition.onend = () => {
      if (recognitionRef.current !== recognition) return
      recognitionRef.current = null

      // Flush anything remaining from this utterance segment
      flushInterimTranscript()

      if (!isMountedRef.current || !shouldKeepListeningRef.current || fatalErrorRef.current) {
        return
      }

      // Restart cleanly with a fresh instance after a brief delay to avoid InvalidStateError
      restartCountRef.current += 1
      if (restartCountRef.current > 20) {
        setError('Voice recognition stopped repeatedly. Click Start Recording to try again.')
        stopSession('idle', { abort: false, flush: true })
        return
      }

      clearRestartTimer()
      restartTimerRef.current = setTimeout(() => {
        if (isMountedRef.current && shouldKeepListeningRef.current && !fatalErrorRef.current) {
          createAndStartRecognition()
        }
      }, 150)
    }

    recognitionRef.current = recognition
    try {
      recognition.start()
    } catch (err) {
      const msg = (err as Error)?.message || 'Could not start speech recognition.'
      setError(`Unable to start voice recognition: ${msg}. Please try again.`)
      stopSession('idle', { abort: true, flush: false })
    }
  }, [lang, destroyRecognitionInstance, flushInterimTranscript, clearRestartTimer, stopSession])

  const startRecognitionSession = useCallback(async () => {
    if (disabled || isRequestingMic) return

    const SpeechCtor = getSpeechRecognitionConstructor()
    if (!SpeechCtor) {
      setIsSupported(false)
      setError(
        'Voice typing is not supported in this browser. Open CredImpact in Google Chrome or Microsoft Edge to use voice typing.'
      )
      return
    }

    if (typeof window !== 'undefined' && !window.isSecureContext) {
      setError('Voice typing requires HTTPS or http://localhost. Open the app via localhost or HTTPS and try again.')
      return
    }

    setError('')
    fatalErrorRef.current = false
    restartCountRef.current = 0
    shouldKeepListeningRef.current = true
    recordingStateRef.current = 'starting'
    setRecordingState('starting')
    setStatusMessage('Checking microphone permission...')

    // Use getUserMedia to verify/request mic permission, then IMMEDIATELY release
    // the stream so SpeechRecognition can exclusively open the microphone without
    // audio-capture conflicts on Windows/Bluetooth headsets.
    if (
      !micPermissionGrantedRef.current &&
      typeof navigator !== 'undefined' &&
      navigator.mediaDevices?.getUserMedia
    ) {
      setIsRequestingMic(true)
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
        stopStreamTracks(stream)
        micPermissionGrantedRef.current = true
      } catch (err) {
        if (isMountedRef.current) {
          setIsRequestingMic(false)
          setError(mapMediaError(err))
        }
        stopSession('idle', { abort: true, flush: false })
        return
      } finally {
        if (isMountedRef.current) {
          setIsRequestingMic(false)
        }
      }
    }

    if (!isMountedRef.current || modeRef.current !== 'voice' || !shouldKeepListeningRef.current) {
      stopSession('idle', { abort: true, flush: false })
      return
    }

    setStatusMessage('Starting speech recognition...')
    createAndStartRecognition()
  }, [disabled, isRequestingMic, createAndStartRecognition, stopSession])

  const handleModeChange = (nextMode: InputMode) => {
    if (nextMode === mode) return
    modeRef.current = nextMode
    if (mode === 'voice' && recordingStateRef.current !== 'idle') {
      stopSession('idle', { abort: false, flush: true })
    }
    setError('')
    setMode(nextMode)
  }

  const handlePause = () => {
    if (recordingStateRef.current === 'idle' || recordingStateRef.current === 'paused') return
    stopSession('paused', { abort: false, flush: true })
  }

  const handleResume = () => {
    if (recordingStateRef.current !== 'paused') return
    void startRecognitionSession()
  }

  const handleStop = () => {
    if (recordingStateRef.current === 'idle') return
    stopSession('idle', { abort: false, flush: true })
  }

  const isActive = recordingState === 'recording' || recordingState === 'starting'

  const textareaClasses =
    className ||
    'w-full resize-y rounded-lg border border-border bg-input px-3.5 py-2.5 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground/70 focus:border-primary focus:outline-none disabled:opacity-60'

  return (
    <div className={containerClassName ? `space-y-2 ${containerClassName}` : 'space-y-2'}>
      {/* Mode Toggle Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div
          className="inline-flex rounded-lg border border-border bg-background p-0.5"
          role="group"
          aria-label="Input mode"
        >
          <button
            type="button"
            disabled={disabled}
            onClick={() => handleModeChange('normal')}
            aria-pressed={mode === 'normal'}
            className={`inline-flex items-center gap-1.5 rounded-md font-semibold transition-colors disabled:opacity-50 ${
              compact ? 'px-2.5 py-1 text-[11px]' : 'px-3 py-1.5 text-xs'
            } ${
              mode === 'normal'
                ? 'bg-primary text-primary-foreground shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            <i className="ti ti-keyboard text-xs" aria-hidden="true" />
            Normal Typing
          </button>

          <button
            type="button"
            disabled={disabled}
            onClick={() => handleModeChange('voice')}
            aria-pressed={mode === 'voice'}
            className={`inline-flex items-center gap-1.5 rounded-md font-semibold transition-colors disabled:opacity-50 ${
              compact ? 'px-2.5 py-1 text-[11px]' : 'px-3 py-1.5 text-xs'
            } ${
              mode === 'voice'
                ? 'bg-primary text-primary-foreground shadow-xs'
                : 'text-muted-foreground hover:text-foreground'
            }`}
          >
            <i className="ti ti-microphone text-xs" aria-hidden="true" />
            Voice Typing
          </button>
        </div>

        {mode === 'voice' && recordingState !== 'idle' && (
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
              recordingState === 'recording'
                ? 'border-destructive/40 bg-destructive/10 text-destructive'
                : recordingState === 'starting'
                  ? 'border-primary/30 bg-secondary text-primary'
                  : 'border-primary/30 bg-secondary text-primary'
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                recordingState === 'recording'
                  ? 'animate-pulse bg-destructive'
                  : recordingState === 'starting'
                    ? 'animate-pulse bg-primary'
                    : 'bg-primary'
              }`}
              aria-hidden="true"
            />
            {recordingState === 'recording'
              ? 'Listening...'
              : recordingState === 'starting'
                ? 'Starting...'
                : 'Paused'}
          </span>
        )}
      </div>

      {/* Voice Controls Panel */}
      {mode === 'voice' && (
        <div className="space-y-2 rounded-lg border border-border bg-secondary/40 p-2.5">
          {isSupported === false && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              <i className="ti ti-microphone-off mt-0.5 shrink-0 text-sm" aria-hidden="true" />
              <span>
                Your browser does not support Web Speech API voice typing. Please use Google Chrome or Microsoft Edge (on HTTPS or localhost), or switch back to Normal Typing.
              </span>
            </div>
          )}

          {!isSecure && isSupported !== false && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              <i className="ti ti-lock-off mt-0.5 shrink-0 text-sm" aria-hidden="true" />
              <span>
                Voice typing requires a secure origin (<code>http://localhost</code> or <code>https://</code>).
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {recordingState === 'idle' && (
              <button
                type="button"
                onClick={() => void startRecognitionSession()}
                disabled={disabled || isRequestingMic || isSupported === false || !isSecure}
                className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <i
                  className={`ti ${isRequestingMic ? 'ti-loader-2 animate-spin' : 'ti-microphone'} text-sm`}
                  aria-hidden="true"
                />
                {isRequestingMic ? 'Requesting Mic...' : 'Start Recording'}
              </button>
            )}

            {isActive && (
              <>
                <button
                  type="button"
                  onClick={handlePause}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-secondary"
                >
                  <i className="ti ti-player-pause text-sm" aria-hidden="true" />
                  Pause
                </button>
                <button
                  type="button"
                  onClick={handleStop}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-destructive px-3 py-1.5 text-xs font-semibold text-white transition-opacity hover:opacity-90"
                >
                  <i className="ti ti-player-stop text-sm" aria-hidden="true" />
                  Stop
                </button>
              </>
            )}

            {recordingState === 'paused' && (
              <>
                <button
                  type="button"
                  onClick={handleResume}
                  disabled={disabled || isRequestingMic}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50"
                >
                  <i
                    className={`ti ${isRequestingMic ? 'ti-loader-2 animate-spin' : 'ti-player-play'} text-sm`}
                    aria-hidden="true"
                  />
                  Resume
                </button>
                <button
                  type="button"
                  onClick={handleStop}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-destructive/40 bg-card px-3 py-1.5 text-xs font-semibold text-destructive transition-colors hover:bg-destructive/10"
                >
                  <i className="ti ti-player-stop text-sm" aria-hidden="true" />
                  Stop
                </button>
              </>
            )}

            <span className="text-[11px] text-muted-foreground">
              {statusMessage ||
                (recordingState === 'idle' && isSupported !== false
                  ? 'Click Start Recording and speak — text appears below and stays editable.'
                  : '')}
            </span>
          </div>

          {/* Live Interim Transcript Preview */}
          {(isActive || interimTranscript) && (
            <div
              aria-live="polite"
              className="rounded-md border border-dashed border-primary/40 bg-card px-3 py-2 text-xs"
            >
              <span className="text-[10px] font-semibold uppercase tracking-wider text-primary">
                Live preview:{' '}
              </span>
              <span className={interimTranscript ? 'italic text-foreground' : 'text-muted-foreground'}>
                {interimTranscript || 'Waiting for speech...'}
              </span>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              <i className="ti ti-alert-triangle mt-0.5 shrink-0 text-sm" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}
        </div>
      )}

      {/* Editable Textarea */}
      <textarea
        id={id}
        name={name}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        rows={rows}
        required={required}
        disabled={disabled}
        maxLength={maxLength}
        aria-label={ariaLabel}
        className={textareaClasses}
      />
    </div>
  )
}

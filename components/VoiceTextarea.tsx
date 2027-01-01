'use client'

import { useState, useRef, useEffect, useCallback } from 'react'

type InputMode = 'normal' | 'voice'
type RecordingState = 'idle' | 'recording' | 'paused'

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
  lang: string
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

function mapMediaError(error: unknown): string {
  const errName = (error as { name?: string })?.name || ''
  if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError') {
    return 'Microphone permission was denied. Allow microphone access in your browser site settings and try again.'
  }
  if (errName === 'NotFoundError' || errName === 'DevicesNotFoundError') {
    return 'No microphone was found on this device. Connect a microphone and try again.'
  }
  if (errName === 'NotReadableError' || errName === 'TrackStartError') {
    return 'Your microphone is already in use by another app or could not be started.'
  }
  if (errName === 'SecurityError') {
    return 'Microphone access requires a secure context (HTTPS or localhost).'
  }
  return 'Could not access your microphone. Please check browser permissions and try again.'
}

function mapSpeechError(code: string): { message: string; fatal: boolean } {
  switch (code) {
    case 'not-allowed':
    case 'service-not-allowed':
      return {
        message: 'Speech recognition permission was denied. Please allow microphone access in your browser settings.',
        fatal: true,
      }
    case 'audio-capture':
      return {
        message: 'No microphone audio was detected. Verify your microphone is connected and enabled.',
        fatal: true,
      }
    case 'no-speech':
      return {
        message: 'No speech detected yet. Keep speaking or click Pause/Stop when done.',
        fatal: false,
      }
    case 'network':
      return {
        message: 'Speech recognition network error. Check your internet connection and try again.',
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
  const [error, setError] = useState('')
  const [isSupported, setIsSupported] = useState<boolean | null>(null)
  const [isRequestingMic, setIsRequestingMic] = useState(false)

  const valueRef = useRef(value)
  const onChangeRef = useRef(onChange)
  const maxLengthRef = useRef(maxLength)
  const modeRef = useRef<InputMode>('normal')
  const isMountedRef = useRef(true)
  const recordingStateRef = useRef<RecordingState>('idle')
  const fatalErrorRef = useRef(false)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  const mediaStreamRef = useRef<MediaStream | null>(null)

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
    const hasMedia = typeof navigator !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia)
    setIsSupported(hasSpeech && hasMedia)
  }, [])

  const releaseMediaStream = useCallback(() => {
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => {
        try {
          track.stop()
        } catch {
          // Ignore track stop errors during cleanup
        }
      })
      mediaStreamRef.current = null
    }
  }, [])

  const stopRecognitionInstance = useCallback((abort = false) => {
    const recognition = recognitionRef.current
    if (!recognition) return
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
    (nextState: RecordingState = 'idle', abort = false) => {
      recordingStateRef.current = nextState
      setRecordingState(nextState)
      setInterimTranscript('')
      stopRecognitionInstance(abort)
      releaseMediaStream()
    },
    [stopRecognitionInstance, releaseMediaStream]
  )

  useEffect(() => {
    return () => {
      recordingStateRef.current = 'idle'
      stopRecognitionInstance(true)
      releaseMediaStream()
    }
  }, [stopRecognitionInstance, releaseMediaStream])

  useEffect(() => {
    if (disabled && recordingStateRef.current !== 'idle') {
      stopSession('idle', true)
    }
  }, [disabled, stopSession])

  const startRecognitionSession = useCallback(async () => {
    if (disabled || isRequestingMic) return

    const SpeechCtor = getSpeechRecognitionConstructor()
    if (!SpeechCtor) {
      setIsSupported(false)
      setError(
        'Voice typing is not supported in this browser. Try Google Chrome, Microsoft Edge, or another browser with Web Speech API support.'
      )
      return
    }

    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setIsSupported(false)
      setError(
        'Microphone access API (getUserMedia) is unavailable. Make sure you are on HTTPS or localhost in a supported browser.'
      )
      return
    }

    setError('')
    fatalErrorRef.current = false
    setIsRequestingMic(true)

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (!isMountedRef.current || modeRef.current !== 'voice') {
        stream.getTracks().forEach((track) => {
          try {
            track.stop()
          } catch {
            // Ignore cleanup errors
          }
        })
        if (isMountedRef.current) setIsRequestingMic(false)
        return
      }
      mediaStreamRef.current = stream
    } catch (err) {
      if (isMountedRef.current) {
        setIsRequestingMic(false)
        setError(mapMediaError(err))
      }
      stopSession('idle', true)
      return
    }

    setIsRequestingMic(false)

    const recognition = new SpeechCtor()
    recognition.continuous = true
    recognition.interimResults = true
    recognition.lang = lang

    recognition.onresult = (event: SpeechRecognitionEventLike) => {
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
        const updated = appendTranscript(valueRef.current, finalChunk, maxLengthRef.current)
        valueRef.current = updated
        onChangeRef.current(updated)
      }

      setInterimTranscript(interimChunk.trim())
    }

    recognition.onerror = (event: SpeechRecognitionErrorEventLike) => {
      const mapped = mapSpeechError(event.error)
      if (mapped.message) {
        setError(mapped.message)
      }
      if (mapped.fatal) {
        fatalErrorRef.current = true
        stopSession('idle', true)
      }
    }

    recognition.onend = () => {
      // Restart automatically if browser ended recognition while user is still recording
      if (recordingStateRef.current === 'recording' && !fatalErrorRef.current) {
        try {
          recognition.start()
        } catch {
          stopSession('paused')
        }
      } else {
        setInterimTranscript('')
      }
    }

    recognitionRef.current = recognition
    recordingStateRef.current = 'recording'
    setRecordingState('recording')
    setInterimTranscript('')

    try {
      recognition.start()
    } catch {
      setError('Could not start speech recognition. Please try clicking Start Recording again.')
      stopSession('idle', true)
    }
  }, [disabled, isRequestingMic, lang, stopSession])

  const handleModeChange = (nextMode: InputMode) => {
    if (nextMode === mode) return
    modeRef.current = nextMode
    if (mode === 'voice' && recordingStateRef.current !== 'idle') {
      stopSession('idle')
    }
    setError('')
    setMode(nextMode)
  }

  const handlePause = () => {
    if (recordingStateRef.current !== 'recording') return
    stopSession('paused')
  }

  const handleResume = () => {
    if (recordingStateRef.current !== 'paused') return
    void startRecognitionSession()
  }

  const handleStop = () => {
    if (recordingStateRef.current === 'idle') return
    stopSession('idle')
  }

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
                : 'border-primary/30 bg-secondary text-primary'
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                recordingState === 'recording' ? 'animate-pulse bg-destructive' : 'bg-primary'
              }`}
              aria-hidden="true"
            />
            {recordingState === 'recording' ? 'Listening...' : 'Paused'}
          </span>
        )}
      </div>

      {/* Voice Controls Panel */}
      {mode === 'voice' && (
        <div className="rounded-lg border border-border bg-secondary/40 p-2.5 space-y-2">
          {isSupported === false && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
            >
              <i className="ti ti-microphone-off mt-0.5 shrink-0 text-sm" aria-hidden="true" />
              <span>
                Your browser does not support Web Speech API voice typing. Please switch to Chrome or Edge (on HTTPS or localhost), or continue using Normal Typing.
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {recordingState === 'idle' && (
              <button
                type="button"
                onClick={() => void startRecognitionSession()}
                disabled={disabled || isRequestingMic || isSupported === false}
                className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <i
                  className={`ti ${isRequestingMic ? 'ti-loader-2 animate-spin' : 'ti-microphone'} text-sm`}
                  aria-hidden="true"
                />
                {isRequestingMic ? 'Requesting Mic...' : 'Start Recording'}
              </button>
            )}

            {recordingState === 'recording' && (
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
              {recordingState === 'idle' && isSupported !== false
                ? 'Speak clearly — text appends to the editor below and stays editable.'
                : recordingState === 'paused'
                  ? 'Recording paused. Edit text below or click Resume.'
                  : recordingState === 'recording'
                    ? 'Finalized phrases are added directly to the textarea.'
                    : ''}
            </span>
          </div>

          {/* Live Interim Transcript Preview */}
          {(recordingState === 'recording' || interimTranscript) && (
            <div
              aria-live="polite"
              className="rounded-md border border-dashed border-primary/40 bg-card px-3 py-2 text-xs"
            >
              <span className="font-semibold uppercase tracking-wider text-[10px] text-primary">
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

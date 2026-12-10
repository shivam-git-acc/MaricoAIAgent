/**
 * Browser speech, in the retailer's language.
 *
 * Recognition language comes from the session's *active* language, so a mid-call
 * switch moves the microphone with the conversation. Playback picks the best installed
 * voice for the same tag -- see `pickVoice`, which exists because the browser's own
 * default read Hindi in a Chinese voice.
 *
 * The limits are real and are not hidden: the Web Speech API is Chrome-only in
 * practice, has no code-mixing model (a Hindi recogniser transcribes an English brand
 * name phonetically), and has no Odia or Assamese at all. That is precisely why the
 * backend keeps a SpeechPort: a server-side Indic provider replaces this hook without
 * the conversation layer noticing. Until then, typing stays available at all times and
 * is the demo-safe path.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { pickVoice } from './pickVoice'

export const BROWSER_TAGS: Record<string, string | null> = {
  Hindi: 'hi-IN',
  English: 'en-IN',
  Tamil: 'ta-IN',
  Telugu: 'te-IN',
  Marathi: 'mr-IN',
  Gujarati: 'gu-IN',
  Kannada: 'kn-IN',
  Malayalam: 'ml-IN',
  Bengali: 'bn-IN',
  Odia: null,
  Assamese: null,
}

type SpeechRecognitionLike = {
  lang: string
  continuous: boolean
  interimResults: boolean
  maxAlternatives: number
  start: () => void
  stop: () => void
  abort: () => void
  onresult: ((event: any) => void) | null
  onerror: ((event: any) => void) | null
  onend: (() => void) | null
}

function recognitionConstructor(): (new () => SpeechRecognitionLike) | null {
  const w = window as any
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null
}

export interface VoiceOptions {
  language: string
  onFinal: (text: string) => void
}

export function useVoice({ language, onFinal }: VoiceOptions) {
  const tag = BROWSER_TAGS[language] ?? null
  const supported = tag !== null && recognitionConstructor() !== null

  const [listening, setListening] = useState(false)
  const [interim, setInterim] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [speaking, setSpeaking] = useState(false)
  // The name of the voice actually used, surfaced so a demo can see at a glance which
  // one the platform handed over. "It sounds Chinese" took a while to diagnose with
  // this hidden.
  const [voiceName, setVoiceName] = useState<string | null>(null)

  // getVoices() is empty on the first call in Chrome and fills in asynchronously, so
  // reading it at the moment of speaking is a race -- and losing it means no voice is
  // attached and the browser's default reads the line. The list is kept warm here
  // instead, which is the whole of the original bug.
  const voices = useRef<SpeechSynthesisVoice[]>([])
  useEffect(() => {
    const synthesis = window.speechSynthesis
    if (!synthesis) return
    const refresh = () => { voices.current = synthesis.getVoices() }
    refresh()
    synthesis.addEventListener?.('voiceschanged', refresh)
    return () => synthesis.removeEventListener?.('voiceschanged', refresh)
  }, [])

  const recogniser = useRef<SpeechRecognitionLike | null>(null)
  // Held in a ref so a language switch or a re-render never swaps the callback out
  // from under a recognition session that is already running. Written in an effect
  // rather than during render, because a ref written during render is not a render
  // output and React makes no promise about when it lands.
  const finalHandler = useRef(onFinal)
  useEffect(() => { finalHandler.current = onFinal }, [onFinal])

  const stop = useCallback(() => {
    recogniser.current?.stop()
    recogniser.current = null
    setListening(false)
    setInterim('')
  }, [])

  const listen = useCallback(() => {
    const Recognition = recognitionConstructor()
    if (!Recognition || tag === null) {
      setError(
        tag === null
          ? `The browser has no speech recognition for ${language}. Please type instead.`
          : 'This browser has no speech recognition. Chrome supports it; please type instead.',
      )
      return
    }

    // Speaking over the retailer is worse than a pause: stop playback before opening
    // the microphone, or the agent's own voice is transcribed as their reply.
    window.speechSynthesis?.cancel()
    setSpeaking(false)

    const recognition = new Recognition()
    recognition.lang = tag
    recognition.continuous = false
    recognition.interimResults = true
    recognition.maxAlternatives = 1

    recognition.onresult = (event: any) => {
      let settled = ''
      let provisional = ''
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index]
        if (result.isFinal) settled += result[0].transcript
        else provisional += result[0].transcript
      }
      setInterim(provisional)
      if (settled.trim()) {
        setInterim('')
        finalHandler.current(settled.trim())
      }
    }
    recognition.onerror = (event: any) => {
      const code = event?.error ?? 'unknown'
      setError(
        code === 'not-allowed'
          ? 'Microphone permission was refused.'
          : code === 'no-speech'
            ? 'I did not catch that.'
            : `Speech recognition stopped: ${code}.`,
      )
      setListening(false)
    }
    recognition.onend = () => {
      setListening(false)
      setInterim('')
      recogniser.current = null
    }

    setError(null)
    recogniser.current = recognition
    recognition.start()
    setListening(true)
  }, [language, tag])

  const speak = useCallback(
    (text: string) => {
      const synthesis = window.speechSynthesis
      if (!synthesis || !text.trim() || tag === null) return
      synthesis.cancel()

      const utterance = new SpeechSynthesisUtterance(text)
      utterance.lang = tag
      const installed = voices.current.length ? voices.current : synthesis.getVoices()
      voices.current = installed
      const match = pickVoice(installed, tag)
      if (match) utterance.voice = match as SpeechSynthesisVoice
      setVoiceName(match?.name ?? null)
      // Slightly under natural pace. A telecaller reading an order back wants to be
      // followed, and a wrong figure the retailer did not catch is the expensive kind.
      utterance.rate = 0.95
      utterance.onstart = () => setSpeaking(true)
      utterance.onend = () => setSpeaking(false)
      utterance.onerror = () => setSpeaking(false)
      synthesis.speak(utterance)
    },
    [tag],
  )

  const hush = useCallback(() => {
    window.speechSynthesis?.cancel()
    setSpeaking(false)
  }, [])

  useEffect(() => () => {
    recogniser.current?.abort()
    window.speechSynthesis?.cancel()
  }, [])

  // The microphone has to follow the conversation: a retailer who switched to English
  // mid-call must not keep being transcribed by a Hindi recogniser. This is teardown
  // of an external system on a prop change, so the state update is the point of it.
  const spokenLanguage = useRef(language)
  useEffect(() => {
    if (spokenLanguage.current === language) return
    spokenLanguage.current = language
    recogniser.current?.abort()
    recogniser.current = null
    // oxlint-disable-next-line react/set-state-in-effect
    setListening(false)
    // oxlint-disable-next-line react/set-state-in-effect
    setInterim('')
  }, [language])

  return {
    supported, tag, listening, interim, error, speaking, voiceName,
    listen, stop, speak, hush,
    clearError: () => setError(null),
  }
}

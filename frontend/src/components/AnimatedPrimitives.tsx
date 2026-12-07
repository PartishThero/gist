import React, { useEffect, useRef, useState } from 'react'
import { animate, motion, useReducedMotion } from 'motion/react'

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]

interface AnimatedRowProps {
  rowId: string
  children: React.ReactNode
  index: number
  animateOnMount: boolean
  isElevated?: boolean
}

/**
 * Coordinates smooth row entrance on initial mount, a short exit when a row is
 * removed (needs an <AnimatePresence> around the list), and layout position
 * transitions for reordering, pinning, and priority changes.
 */
export function AnimatedRow({
  rowId,
  children,
  index,
  animateOnMount,
  isElevated = false,
}: AnimatedRowProps) {
  const reduced = useReducedMotion()
  const shouldAnimateMount = animateOnMount && !reduced
  const delay = shouldAnimateMount ? Math.min(index * 0.032, 0.19) : 0

  return (
    <motion.div
      layout={reduced ? false : 'position'}
      layoutId={reduced ? undefined : `feed-row-${rowId}`}
      className={`w-full min-w-0 relative ${isElevated ? 'z-10' : 'z-0'}`}
      initial={shouldAnimateMount ? { opacity: 0, y: 6 } : false}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={
        reduced
          ? { opacity: 0, transition: { duration: 0.01 } }
          : { opacity: 0, scale: 0.97, transition: { duration: 0.16, ease: EASE_OUT_EXPO } }
      }
      transition={{
        layout: {
          duration: reduced ? 0 : 0.24,
          ease: EASE_OUT_EXPO,
        },
        opacity: {
          duration: reduced ? 0.01 : 0.2,
          delay,
          ease: EASE_OUT_EXPO,
        },
        y: {
          duration: reduced ? 0.01 : 0.22,
          delay,
          ease: EASE_OUT_EXPO,
        },
      }}
    >
      {children}
    </motion.div>
  )
}

interface CountUpProps {
  value: number
  className?: string
}

/**
 * Animates between numbers. Starts from whatever is currently on screen, so
 * rapid changes glide instead of snapping. The first render shows the value
 * immediately (no count-up from zero on load).
 */
export function CountUp({ value, className = '' }: CountUpProps) {
  const reduced = useReducedMotion()
  const [display, setDisplay] = useState(value)
  const liveRef = useRef(value)
  const isFirstRef = useRef(true)

  useEffect(() => {
    if (isFirstRef.current || reduced) {
      isFirstRef.current = false
      liveRef.current = value
      setDisplay(value)
      return
    }
    if (liveRef.current === value) return

    const controls = animate(liveRef.current, value, {
      duration: 0.3,
      ease: EASE_OUT_EXPO,
      onUpdate: (v) => {
        liveRef.current = v
        setDisplay(Math.round(v))
      },
      onComplete: () => {
        liveRef.current = value
        setDisplay(value)
      },
    })
    return () => controls.stop()
  }, [value, reduced])

  return <span className={`tabular-nums ${className}`}>{display}</span>
}
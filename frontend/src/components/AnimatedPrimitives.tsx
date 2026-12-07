import React, { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]

interface AnimatedRowProps {
  rowId: string
  children: React.ReactNode
  index: number
  animateOnMount: boolean
  isElevated?: boolean
}

/**
 * Coordinates smooth row entrance on initial mount alongside Framer Motion
 * layout position transitions for reordering, pinning, and priority changes.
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
      animate={{ opacity: 1, y: 0 }}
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

export function CountUp({ value, className = '' }: CountUpProps) {
  const reduced = useReducedMotion()
  const [display, setDisplay] = useState(value)
  const prevRef = useRef(value)
  const hasHydratedRef = useRef(false)

  useEffect(() => {
    if (reduced || !hasHydratedRef.current) {
      setDisplay(value)
      prevRef.current = value
      if (value > 0) hasHydratedRef.current = true
      return
    }
    const start = prevRef.current
    const diff = value - start
    if (diff === 0) return

    const duration = 220
    const startTime = performance.now()
    let rafId = 0

    const tick = (now: number) => {
      const elapsed = now - startTime
      const t = Math.min(elapsed / duration, 1)
      const eased = 1 - Math.pow(1 - t, 3)
      setDisplay(Math.round(start + diff * eased))
      if (t < 1) {
        rafId = requestAnimationFrame(tick)
      } else {
        prevRef.current = value
      }
    }

    rafId = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafId)
  }, [value, reduced])

  return <span className={`tabular-nums ${className}`}>{display}</span>
}

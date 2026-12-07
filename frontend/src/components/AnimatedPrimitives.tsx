import React, { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]

interface AnimatedRowProps {
  children: React.ReactNode
  index: number
  animateOnMount: boolean
}

/**
 * Entrance animation runs on first load only (no re-stagger on filter/search changes),
 * and honors prefers-reduced-motion.
 */
export function AnimatedRow({ children, index, animateOnMount }: AnimatedRowProps) {
  const reduced = useReducedMotion()
  const shouldAnimate = animateOnMount && !reduced
  const delay = shouldAnimate ? Math.min(index * 0.035, 0.21) : 0

  return (
    <motion.div
      className="w-full min-w-0"
      initial={shouldAnimate ? { opacity: 0, y: 6 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: shouldAnimate ? 0.22 : 0,
        delay,
        ease: EASE_OUT_EXPO,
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

    const duration = 240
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

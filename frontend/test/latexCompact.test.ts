import { describe, expect, it } from 'vitest'
import { normalizeCompactLatex, wrapMathOnce } from '@/utils/latex'

describe('compact LaTeX normalization', () => {
  it('repairs model/keyboard shorthand before rendering', () => {
    expect(normalizeCompactLatex('\\3(a+c)')).toBe('\\sqrt{3}(a+c)')
    expect(normalizeCompactLatex('sqrt{3}')).toBe('\\sqrt{3}')
    expect(normalizeCompactLatex('\\sqrt3')).toBe('\\sqrt{3}')
    expect(normalizeCompactLatex('\\frac43')).toBe('\\frac{4}{3}')
    expect(normalizeCompactLatex('30^circ')).toBe('30^\\circ')
  })

  it('wraps exactly one pair of dollar delimiters even for malformed input', () => {
    expect(wrapMathOnce('$$x+1')).toBe('$x+1$')
    expect(wrapMathOnce('$x+1$')).toBe('$x+1$')
    expect(wrapMathOnce('\\frac43')).toBe('$\\frac{4}{3}$')
  })
})

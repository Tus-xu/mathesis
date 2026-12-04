import { describe, expect, it } from 'vitest'
import { autoWrapInlineMath, normalizeCompactLatex, wrapMathOnce } from '@/utils/latex'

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

  it('auto-wrap problem text formulas without touching Chinese prose', () => {
    const text = autoWrapInlineMath(
      '已知双曲线 x^2/a^2 - y^2/b^2 = 1 (a>0,b>0) 的左焦点为 F，满足 |FA|=|FP|，∠FAP=30°，求离心率'
    )
    expect(text).toContain('$x^2/a^2 - y^2/b^2 = 1 (a>0,b>0)$')
    expect(text).toContain('$|FA|=|FP|$')
    expect(text).toContain('$\\angle FAP=30^\\circ$')
    expect(text).toContain('已知双曲线')
  })
})

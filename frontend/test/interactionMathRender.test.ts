/**
 * 交互卡 LaTeX 渲染回归：
 * - cloze 的 AI 原生 body_latex 常不带 $ 定界符，不能再把 \frac/\boxed 当源码显示；
 * - expr_input 的 prompt 必须走 LatexText，符号键显示人类可读标签而非原始命令。
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ClozeFill from '@/components/chat/interaction/ClozeFill.vue'
import ExprInput from '@/components/chat/interaction/ExprInput.vue'
import BinaryJudge from '@/components/chat/interaction/BinaryJudge.vue'

describe('交互卡数学渲染', () => {
  it('cloze 纯 LaTeX 模板一次成图，空位可点击并提交', async () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`f(x)=\frac{(\sin x-\cos x)\cdot \boxed{\vphantom{X}}}{\sin x}`,
          blanks: [{ id: 'b1', answer_kind: 'expression' }],
          palette_by_blank: { b1: [String.raw`2\sin x\cos x`, String.raw`\sin x\cos x`] },
        },
      },
    })

    expect(w.find('[data-soc-cloze-math]').exists()).toBe(true)
    expect(w.find('.katex').exists()).toBe(true)
    // MathML 的 annotation 保留原始源码（屏幕阅读器/复制用）；可见层 .katex-html 不得出现源码。
    const visible = w.find('.ix-cz-math .katex-html')
    expect(visible.exists()).toBe(true)
    expect(visible.text()).not.toContain('\\frac')
    expect(visible.text()).not.toContain('\\boxed')

    const blank = w.find('[data-cz-blank="b1"]')
    expect(blank.exists()).toBe(true)
    await blank.trigger('click')
    const opts = w.findAll('.ix-cz-opt')
    expect(opts).toHaveLength(2)
    expect(opts[0].find('.katex').exists()).toBe(true)
    await opts[0].trigger('click')
    await w.find('.ix-submit').trigger('click')
    expect(w.emitted('submit')?.[0]?.[0]).toEqual({
      blanks: { b1: String.raw`2\sin x\cos x` },
    })
  })

  it('expr_input prompt 里的裸下标/上标转为可读字符', async () => {
    const w = mount(ExprInput, {
      props: {
        spec: { prompt: '写出 l_1 与 y_0^2 的关系', keypad: ['y', '^2'] },
      },
    })
    const text = w.find('.ix-ei-prompt').text()
    expect(text).toContain('l₁')
    expect(text).toContain('y₀²')
    expect(text).not.toContain('l_1')
  })

  it('expr_input prompt 走 KaTeX，keypad 原始命令显示可读标签，输入有预览', async () => {
    const w = mount(ExprInput, {
      props: {
        spec: {
          prompt: String.raw`在 $x \ne k\pi$ 的前提下，写出化简后的 $f(x)$`,
          keypad: ['x', String.raw`\frac{}{}`, String.raw`\sin`, String.raw`\pi`],
        },
      },
    })

    expect(w.find('.ix-ei-prompt .katex').exists()).toBe(true)
    expect(w.find('.ix-ei-prompt').text()).not.toContain('$x')
    const keyLabel = (value: string) =>
      w.findAll('.ix-as-key').find((k) => k.attributes('data-palette-key') === value)?.text()
    expect(keyLabel('\\frac{}{}')).toBe('a/b')
    expect(keyLabel('\\sin')).toBe('sin')
    expect(keyLabel('\\pi')).toBe('π')

    await w.find('[data-soc-expr-input]').setValue(String.raw`2\sin x\cos x`)
    expect(w.find('[data-soc-expr-preview] .katex').exists()).toBe(true)
  })
})

describe('cloze 空位协议兼容', () => {
  it('识别 \square_1 / \Box 空位并保持可点击', async () => {
    // 回归：\square_1} 里的 } 属于外层分母，不能被占位归一吃掉。
    const outer = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`d=\dfrac{(-k)(a^2-b^2)}{\sqrt{a^2k^2+b^2}\;\square_1}`,
          blanks: [{ id: 'b1', answer_kind: 'expression' }],
          palette_by_blank: { b1: [String.raw`\sqrt{1+k^2}`] },
        },
      },
    })
    expect(outer.find('[data-soc-cloze-math]').exists()).toBe(true)
    expect(outer.find('.katex-error').exists()).toBe(false)
    expect(outer.find('[data-cz-blank="b1"]').exists()).toBe(true)

    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`-a^2k+k\,b^2=k\bigl(\square_1\bigr)`,
          blanks: [{ id: 'b1', answer_kind: 'expression' }],
          palette_by_blank: { b1: [String.raw`-a^2`, String.raw`+b^2`, String.raw`-a^2+b^2`] },
        },
      },
    })
    expect(w.find('[data-soc-cloze-math]').exists()).toBe(true)
    expect(w.find('[data-cz-blank="b1"]').exists()).toBe(true)
    await w.find('[data-cz-blank="b1"]').trigger('click')
    const opts = w.findAll('.ix-cz-opt')
    expect(opts).toHaveLength(3)
    await opts[2].trigger('click')
    await w.find('.ix-submit').trigger('click')
    expect(w.emitted('submit')?.[0]?.[0]).toEqual({ blanks: { b1: String.raw`-a^2+b^2` } })
  })
})

describe('cloze 中文连接词 + 裸 LaTeX', () => {
  it('中文说明与公式混排时不显示源码', async () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`x_0=-\frac{2km}{b^2}{2\left(\frac{1}{a^2}+\frac{k^2}{b^2}\right)}=\frac{km}{b^2}\cdot\frac{a^2b^2}{b^2+a^2k^2};\quad 由\ m^2=\boxed{1}\ 且\ k<0,\ 所以\ \boxed{2}`,
          blanks: [{ id: 'b1' }, { id: 'b2' }],
          palette_by_blank: { b1: [String.raw`\frac{a^2b^2}{b^2+a^2k^2}`], b2: ['正'] },
        },
      },
    })
    expect(w.find('[data-soc-cloze-math]').exists()).toBe(true)
    expect(w.findAll('[data-cz-blank]')).toHaveLength(2)
    const visible = w.find('.ix-cz-math .katex-html')
    expect(visible.text()).not.toContain('\\frac')
    expect(visible.text()).not.toContain('\\boxed')
  })
})

describe('cloze 嵌套 vphantom 空位', () => {
  it('识别 \\boxed{\\vphantom{\\frac{b}{a}}}，不留下不可点的 KaTeX 源码', async () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`由 P 的坐标得 d=\frac{(a^2-b^2)t}{\sqrt{a^2t^2+b^2}\sqrt{1+t^2}}。两边平方作差得 \boxed{\vphantom{(at^2-b)^2}}\ge 0，故 d\le \boxed{\vphantom{a-b}}。等号在 t^2=\boxed{\vphantom{\frac{b}{a}}}，即 k=\boxed{\vphantom{-\sqrt{\frac{b}{a}}}} 时成立。`,
          blanks: [{ id: 'b1' }, { id: 'b2' }, { id: 'b3' }, { id: 'b4' }],
          palette_by_blank: {
            b1: [String.raw`(at^2-b)^2`], b2: ['a-b'], b3: ['b/a'], b4: [String.raw`-\sqrt{b/a}`],
          },
        },
      },
    })
    expect(w.find('.katex-error').exists()).toBe(false)
    expect(w.findAll('[data-cz-blank]')).toHaveLength(4)
    expect(w.find('.ix-cz-math').text()).not.toContain('\\vphantom')
  })
})

describe('cloze 混合 $ 文本 + 嵌套 vphantom', () => {
  it('真实证明卡的 $...$ 正文也能生成 4 个可点空位', () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`由 $d=\dfrac{(a^2-b^2)t}{\sqrt{a^2t^2+b^2}\sqrt{1+t^2}}$。两边平方作差得 $\boxed{\vphantom{(at^2-b)^2}}\ge 0$，故 $d\le \boxed{\vphantom{a-b}}$。等号在 $t^2=\boxed{\vphantom{\frac{b}{a}}}$，即 $k=\boxed{\vphantom{-\sqrt{\frac{b}{a}}}}$ 时成立。`,
          blanks: [{ id: 'b1' }, { id: 'b2' }, { id: 'b3' }, { id: 'b4' }],
          palette_by_blank: {
            b1: [String.raw`(at^2-b)^2`], b2: ['a-b'], b3: ['b/a'], b4: [String.raw`-\sqrt{b/a}`],
          },
        },
      },
    })
    expect(w.find('[data-soc-cloze-math]').exists()).toBe(false)
    expect(w.findAll('.ix-cz-blank')).toHaveLength(4)
    expect(w.text()).not.toContain('\\vphantom')
  })
})

describe('cloze 裸 □ 占位', () => {
  it('没有 _id 的 □ 按出现顺序补 id，保持可点', () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`切线方程：$\frac{xx_0}{a^2}+\frac{yy_0}{b^2}=□$；由斜率得 $k=□\frac{b^2x_0}{a^2y_0}$。令 $S=□$，则 $P(□\frac{a^2k}{S},□\frac{b^2}{S})$，且 $P$ 在第一象限故 $k<0$。`,
          blanks: [{ id: 'b1' }, { id: 'b2' }, { id: 'b3' }, { id: 'b4' }, { id: 'b5' }],
          palette_by_blank: {
            b1: ['1'], b2: ['-'], b3: ['-'], b4: ['b²'], b5: ['正'],
          },
        },
      },
    })
    expect(w.findAll('.ix-cz-blank')).toHaveLength(5)
    expect(w.find('.ix-cz-body').text()).not.toContain('□_')
  })
})

describe('binary 选项本地化', () => {
  it('yes/no 显示为 是/否，提交仍用原 id', async () => {
    const w = mount(BinaryJudge, {
      props: {
        spec: {
          question: 'k<0 是否成立？',
          options: [{ id: 'yes', label: 'yes' }, { id: 'no', label: 'no' }],
        },
      },
    })
    const labels = w.findAll('.ix-bj-label').map((x) => x.text())
    expect(labels).toEqual(['是', '否'])
    await w.findAll('.ix-bj-opt')[0].trigger('click')
    await w.find('.ix-submit').trigger('click')
    expect(w.emitted('submit')?.[0]?.[0]).toEqual({ choice: 'yes' })
  })
})

describe('cloze 多空位', () => {
  it('三个 boxed 空位都可以点击', async () => {
    const w = mount(ClozeFill, {
      props: {
        spec: {
          body_latex: String.raw`l_1:\;\boxed{1}\;=\;0,\qquad d=\dfrac{\left|\boxed{2}\right|}{\sqrt{\boxed{3}}}`,
          blanks: [{id:'b1'},{id:'b2'},{id:'b3'}],
          palette_by_blank: { b1:['x+ky'], b2:['x_0+ky_0'], b3:['1+k^2'] },
        },
      },
    })
    expect(w.findAll('[data-cz-blank]')).toHaveLength(3)
  })
})

<template><div v-if="false" /></template>

<script lang="ts">
import Component from 'vue-class-component'
import { Mixins, Watch } from 'vue-property-decorator'
import BaseMixin from '@/components/mixins/base'
import ThemeMixin from '@/components/mixins/theme'
import { pattern, patterns } from '@/klippantry/infill'
import './appearance.css'

/**
 * Corners, transparency and page pattern, for every theme alike. The values are on the
 * root element, because dialogs are shown outside of the app element. A theme without
 * any of these set looks exactly as in Mainsail.
 */
@Component
export default class Appearance extends Mixins(BaseMixin, ThemeMixin) {
    get look() {
        const { cornerRadius, panelOpacity, panelBlur, pagePattern, primary } = this.$store.state.gui.uiSettings
        const corners = cornerRadius ?? this.theme.corners ?? null
        const glass = panelOpacity < 100
        const drawn = patterns.includes(pagePattern) && this.mainBgImage === null

        return {
            classes: { 'kp-corners': corners !== null, 'kp-glass': glass, 'kp-pattern': drawn },
            values: {
                '--kp-radius': corners === null ? null : `${corners}px`,
                '--kp-opacity': glass ? `${panelOpacity}%` : null,
                '--kp-blur': glass && panelBlur > 0 ? `blur(${panelBlur}px)` : null,
                '--kp-pattern': drawn ? pattern(pagePattern, this.themeMode === 'light' ? '#0000002e' : '#ffffff24') : null,
                '--kp-accent': primary.slice(0, 7),
                '--kp-on-accent': this.readable(primary),
            } as Record<string, string | null>,
        }
    }

    readable(color: string): string {
        const [r, g, b] = [1, 3, 5].map((i) => {
            const v = parseInt(color.slice(i, i + 2), 16) / 255
            return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
        })
        return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.2 ? '#17191a' : '#ffffff'
    }

    @Watch('look', { immediate: true })
    apply() {
        const root = document.documentElement
        for (const [name, on] of Object.entries(this.look.classes)) root.classList.toggle(name, on)
        for (const [name, value] of Object.entries(this.look.values)) root.style.setProperty(name, value)
    }

    // Mainsail replaces the class of the root element when the mode changes
    @Watch('themeMode')
    themeModeChanged() {
        this.$nextTick(() => this.apply())
    }
}
</script>

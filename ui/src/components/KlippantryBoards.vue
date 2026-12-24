<template><div v-if="false" /></template>

<script lang="ts">
import Component from 'vue-class-component'
import { Mixins, Watch } from 'vue-property-decorator'
import BaseMixin from '@/components/mixins/base'
import { listen } from '@/klippantry'

@Component
export default class KlippantryBoards extends Mixins(BaseMixin) {
    end: (() => void) | null = null

    get language(): string {
        return this.$store.state.gui.general.language
    }

    get printerPath(): string {
        return this.$store.state.socket.path ?? ''
    }

    mounted() {
        this.show()
    }

    beforeDestroy() {
        this.end?.()
    }

    @Watch('language')
    @Watch('printerPath')
    show() {
        this.end?.()
        this.end = listen({
            path: this.printerPath,
            language: this.language,
            go: (path) => this.$router.push(path),
        })
    }
}
</script>

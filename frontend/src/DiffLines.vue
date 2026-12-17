<template>
  <ul class="diff-lines list-unstyled mb-0">
    <li v-for="rule in diff.added" :key="`a${rule.id}`" class="text-success added">+ {{ describe(rule) }} (there now, not then)</li>
    <li v-for="rule in diff.removed" :key="`r${rule.id}`" class="text-danger removed">- {{ describe(rule) }} (there then, gone now)</li>
    <li v-for="change in diff.changed" :key="`c${change.rule.id}`" class="text-warning changed">
      ~ {{ describe(change.rule) }}:
      <span v-for="(value, field) in change.fields" :key="field" class="me-2">{{ field }} {{ JSON.stringify(value.old) }} &rarr; {{ JSON.stringify(value.new) }}</span>
    </li>
    <li v-if="diff.order_changed" class="text-warning order-changed">the order differs</li>
    <li v-if="same" class="text-muted same">no differences</li>
  </ul>
</template>

<script>
import { describe } from '@/describeRule';

export default {
  props: { diff: { type: Object, required: true } },
  computed: {
    same() {
      const d = this.diff;
      return !d.added.length && !d.removed.length && !d.changed.length && !d.order_changed;
    },
  },
  methods: { describe },
};
</script>

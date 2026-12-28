<!-- src/App.vue -->
<template>
  <a href="#main" class="visually-hidden-focusable skip-link">Skip to content</a>
  <header class="shell">
    <nav ref="nav" class="shell-nav" aria-label="Main" @keydown.esc="closeMenu" @focusout="leaveMenu">
      <router-link to="/" class="shell-brand"><img src="@/assets/patyk-40-40.png" alt="" width="28" height="28"> Patyk</router-link>
      <button ref="menuButton" type="button" class="btn shell-menu-button" :aria-expanded="String(menuOpen)" aria-controls="shell-links" @click="menuOpen = !menuOpen">Menu</button>
      <ul id="shell-links" class="shell-links" :class="{ open: menuOpen }">
        <li><router-link to="/candidates">Candidates</router-link></li>
        <li><router-link to="/acl">ACL</router-link></li>
        <li><router-link to="/networks">Networks</router-link></li>
        <li><router-link to="/history">History</router-link></li>
        <li><router-link to="/configuration">Configuration</router-link></li>
      </ul>
      <button type="button" class="btn theme-toggle" aria-label="Light theme" :aria-pressed="String(theme === 'light')" @click="toggleTheme">
        <span aria-hidden="true">{{ theme === 'light' ? '\u2600' : '\u263E' }}</span>
      </button>
    </nav>
  </header>
  <main id="main" tabindex="-1" class="shell-main">
    <div role="status">
      <div v-if="routers.none && $route.path !== '/configuration'" class="alert alert-warning no-routers">
        Patyk is not managing any router. Set one up on the <router-link to="/configuration">Configuration page</router-link>.
      </div>
    </div>
    <router-view />
  </main>
</template>

<script>
import { loadNetworks, routers } from '@/networks';

const THEME_KEY = 'patyk-theme'; // string; the same key the inline script in index.html reads

export default {
  name: 'App',
  data() {
    return { menuOpen: false, routers, theme: document.documentElement.dataset.bsTheme || 'dark' };
  },
  methods: {
    closeMenu() {
      if (!this.menuOpen) return;
      this.menuOpen = false;
      this.$refs.menuButton.focus();
    },
    // Tab out of the open menu closes it; a null relatedTarget (a click on something unfocusable) is clickOutside's job
    leaveMenu(event) {
      if (event.relatedTarget && !this.$refs.nav.contains(event.relatedTarget)) this.menuOpen = false;
    },
    clickOutside(event) {
      if (!this.$refs.nav.contains(event.target)) this.menuOpen = false;
    },
    // ponytail: the theme-color metas and a first visit follow the OS at load only; no live prefers-color-scheme listener, add one if users switch OS theme with the app open
    toggleTheme() {
      this.theme = this.theme === 'light' ? 'dark' : 'light';
      document.documentElement.dataset.bsTheme = this.theme;
      try {
        localStorage.setItem(THEME_KEY, this.theme);
      } catch {
        // storage blocked: the choice lasts until the page is closed
      }
    },
  },
  mounted() {
    document.addEventListener('click', this.clickOutside);
    loadNetworks().catch(error => { console.error(error); });
  },
  unmounted() {
    document.removeEventListener('click', this.clickOutside);
  },
  watch: {
    $route() {
      this.menuOpen = false;
    },
  },
};
</script>

<style scoped>
.skip-link:focus {
  position: fixed;
  top: var(--p-space-2);
  left: var(--p-space-2);
  z-index: var(--p-z-skip);
  padding: var(--p-space-2) var(--p-space-3);
  background: var(--p-surface);
  color: var(--p-text);
}
/* The header must stay above the ACL sticky columns (z-index var(--p-z-sticky-col), ACLPage.vue). */
.shell {
  position: sticky;
  top: 0;
  z-index: var(--p-z-header);
  background: var(--p-raised);
  border-bottom: 1px solid var(--p-border);
}
.shell-nav {
  display: flex;
  align-items: center;
  gap: var(--p-space-2) var(--p-space-3);
  min-height: 56px;
  padding: 0 var(--p-space-3);
}
.shell-brand {
  display: flex;
  align-items: center;
  min-height: var(--p-target);
  gap: var(--p-space-2);
  font-weight: 600;
  color: var(--p-text);
  text-decoration: none;
}
.shell-links {
  display: flex;
  gap: var(--p-space-3);
  margin: 0;
  padding: 0;
  list-style: none;
}
.shell-links a {
  display: block;
  padding: var(--p-space-2) 0;
  border-bottom: 3px solid transparent;
  color: var(--p-text);
  text-decoration: none;
}
.shell-links a[aria-current='page'] {
  border-bottom-color: var(--p-accent);
  font-weight: 600;
}
.shell-menu-button,
.theme-toggle {
  border: 1px solid var(--p-border-strong);
  color: var(--p-text);
  min-width: var(--p-target);
  min-height: var(--p-target);
}
/* Bootstrap paints the border from these variables on hover, active and focus-visible */
.shell-menu-button,
.theme-toggle {
  --bs-btn-hover-border-color: var(--p-border-strong);
  --bs-btn-active-border-color: var(--p-border-strong);
}
.shell-menu-button {
  display: none;
  margin-left: auto;
}
.theme-toggle {
  margin-left: auto;
}
/* 0.75rem = the old container-fluid gutter */
.shell-main {
  padding: 0.75rem;
}
@media (max-width: 576px) {
  .shell-menu-button {
    display: block;
  }
  .theme-toggle {
    margin-left: 0;
  }
  /* A dropdown under the header keeps the menu button and the theme toggle on one row */
  .shell-links {
    display: none;
    position: absolute;
    top: 100%;
    left: 0;
    right: 0;
    flex-direction: column;
    gap: 0;
    padding: 0 var(--p-space-3) var(--p-space-2);
    background: var(--p-raised);
    border-bottom: 1px solid var(--p-border);
  }
  .shell-links.open {
    display: flex;
  }
  .shell-links a {
    padding: 0.75rem 0;
  }
}
</style>

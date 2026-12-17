<!-- src/components/MenuPage.vue -->
<template>
  <section class="menu-page">
    <div class="menu text-center">
      <h1 class="mb-sm">
        <img src="@/assets/patyk-40-40.png" class="menu-icon" alt=""> The Patyk
      </h1>
      <MacCheck />
      <div v-if="pending" class="alert alert-warning pending-networks">
        <router-link to="/networks">{{ pending }} {{ pending === 1 ? 'interface list needs' : 'interface lists need' }} a network</router-link>
      </div>
      <ul class="list-unstyled">
        <li class="mb-sm"><router-link to="/candidates" class="btn btn-primary">Wifi Candidates</router-link></li>
        <li class="mb-sm"><router-link to="/acl" class="btn btn-primary">ACL Page</router-link></li>
        <li class="mb-sm"><router-link to="/networks" class="btn btn-primary">Networks</router-link></li>
        <li class="mb-sm"><router-link to="/history" class="btn btn-primary">History</router-link></li>
        <li class="mb-sm"><router-link to="/configuration" class="btn btn-secondary">Configuration</router-link></li>
      </ul>
    </div>
    <br/>
  </section>
</template>

<script>
import MacCheck from '@/MacCheck.vue';
import { loadNetworks } from '@/networks';

export default {
  name: 'MenuPage',
  components: { MacCheck },
  data() {
    return { pending: 0 };
  },
  mounted() {
    loadNetworks()
      .then(data => { this.pending = data.pending; })
      .catch(error => { console.error(error); });
  },
};
</script>

<style>
.menu {
  text-align: center;
}
.menu .mac-check .input-group {
  margin-inline: auto;
}
.menu ul {
  list-style-type: none;
  padding: 0;
}
.menu li {
  margin: 10px 0;
}
.menu-icon {
  vertical-align: bottom;
  height: 1.1em; /* Adjust this value to match the text size */
}
</style>

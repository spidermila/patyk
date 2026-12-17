<template>
    <section class="configuration-page">
      <div class="page-narrow">
        <h1 class="text-center">Configuration</h1>
        <dl class="row">
          <dt class="col-sm-3">Log Directory</dt>
          <dd class="col-sm-9">{{ configuration.global.log_dir }}</dd>
          <dt class="col-sm-3">Username</dt>
          <dd class="col-sm-9">{{ configuration.global.username }}</dd>
          <dt class="col-sm-3">Port</dt>
          <dd class="col-sm-9">{{ configuration.global.port }}</dd>
        </dl>
        <h4>Network Devices</h4>
        <table class="table table-striped table-sm table-stack">
          <thead>
            <tr><th>Name</th><th>Address</th><th>Legacy CAPsMAN</th><th>WiFi / new CAPsMAN</th></tr>
          </thead>
          <tbody>
            <tr v-for="device in configuration.devices" :key="device.name">
              <td data-label="Name">{{ device.name }}</td>
              <td data-label="Address">{{ device.address }}</td>
              <td data-label="Legacy CAPsMAN">{{ device.capsman }}</td>
              <td data-label="WiFi">{{ device.wifi }}</td>
            </tr>
          </tbody>
        </table>
        <router-link to="/" class="btn btn-secondary btn-sm">Back</router-link>
        <br>
      </div>
    </section>
  </template>

  <script>
  import axios from 'axios';

  export default {
    data() {
      return {
        configuration: { global: {}, devices: [] }
      };
    },
    mounted() {
      axios.get('/api/configuration')
        .then(response => {
          this.configuration = response.data;
        })
        .catch(error => {
          console.error(error);
        });
    }
  };
  </script>

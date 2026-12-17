import { createApp } from 'vue';
import App from './App.vue'; // Use the main App component
import router from './router';
import './assets/css/bootstrap.trim.css';
import './assets/css/theme.css'; // after Bootstrap: same-specificity overrides win by order

const app = createApp(App);

app.use(router);

app.mount('#app');

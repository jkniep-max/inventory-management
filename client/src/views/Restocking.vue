<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t("restocking.title") }}</h2>
      <p>{{ t("restocking.description") }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t("common.loading") }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label for="restock-budget" class="budget-label">{{
            t("restocking.budget")
          }}</label>
          <span class="budget-value">{{
            formatCurrency(budget, currentCurrency)
          }}</span>
        </div>
        <input
          id="restock-budget"
          v-model.number="budget"
          type="range"
          class="budget-slider"
          min="0"
          :max="maxBudget"
          :step="BUDGET_STEP"
        />
        <div class="budget-scale">
          <span>{{ formatCurrency(0, currentCurrency) }}</span>
          <span>{{ formatCurrency(maxBudget, currentCurrency) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t("restocking.budget") }}</div>
          <div class="stat-value">
            {{ formatCurrency(budget, currentCurrency) }}
          </div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t("restocking.plannedSpend") }}</div>
          <div class="stat-value">
            {{ formatCurrency(recommendation.total_cost, currentCurrency) }}
          </div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t("restocking.remaining") }}</div>
          <div class="stat-value">
            {{ formatCurrency(recommendation.remaining, currentCurrency) }}
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t("restocking.itemCount") }}</div>
          <div class="stat-value">{{ items.length }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">
            {{ t("restocking.recommendations") }} ({{ items.length }})
          </h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="items.length === 0 || submitting"
            @click="placeOrder"
          >
            {{
              submitting ? t("restocking.placing") : t("restocking.placeOrder")
            }}
          </button>
        </div>

        <div v-if="submittedOrder" class="notice notice-success">
          {{
            t("restocking.success", {
              orderNumber: submittedOrder.order_number,
            })
          }}
          <router-link to="/orders" class="notice-link">{{
            t("restocking.viewOrders")
          }}</router-link>
        </div>
        <div v-if="fetchError" class="notice notice-error">
          {{ fetchError }}
        </div>
        <div v-if="submitError" class="notice notice-error">
          {{ submitError }}
        </div>

        <div v-if="items.length === 0" class="empty-state">
          {{ t("restocking.emptyBudget") }}
        </div>
        <div v-else :class="['table-container', { refreshing: fetching }]">
          <table>
            <thead>
              <tr>
                <th>{{ t("restocking.table.sku") }}</th>
                <th>{{ t("restocking.table.itemName") }}</th>
                <th>{{ t("restocking.table.trend") }}</th>
                <th>{{ t("restocking.table.quantity") }}</th>
                <th>{{ t("restocking.table.unitCost") }}</th>
                <th>{{ t("restocking.table.lineTotal") }}</th>
                <th>{{ t("restocking.table.leadTime") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.item_sku">
                <td>
                  <strong>{{ item.item_sku }}</strong>
                </td>
                <td>{{ item.item_name }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{
                    t(`trends.${item.trend}`)
                  }}</span>
                </td>
                <td>
                  <strong>{{ item.quantity }}</strong>
                  <span
                    v-if="item.quantity < item.target_quantity"
                    class="partial-qty"
                  >
                    {{
                      t("restocking.ofTarget", { target: item.target_quantity })
                    }}
                  </span>
                </td>
                <td>
                  {{
                    formatCurrencyWithDecimals(
                      item.unit_cost,
                      currentCurrency,
                      2,
                    )
                  }}
                </td>
                <td>
                  <strong>{{
                    formatCurrencyWithDecimals(
                      item.line_total,
                      currentCurrency,
                      2,
                    )
                  }}</strong>
                </td>
                <td>
                  {{
                    t("orders.submittedOrders.days", {
                      count: item.lead_time_days,
                    })
                  }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount } from "vue";
import { api } from "../api";
import { useI18n } from "../composables/useI18n";
import { formatCurrency, formatCurrencyWithDecimals } from "../utils/currency";

const BUDGET_STEP = 100;
const DEBOUNCE_MS = 250;

export default {
  name: "Restocking",
  setup() {
    // Global filters (warehouse/category/etc.) are intentionally not used here:
    // demand forecasts carry no warehouse or category dimension.
    const { t, currentCurrency } = useI18n();

    const loading = ref(true);
    const error = ref(null);
    const fetching = ref(false);
    // Refetch failures are shown inline so the last good results stay visible.
    const fetchError = ref(null);
    const budget = ref(0);
    const maxBudget = ref(0);
    const recommendation = ref({ items: [], total_cost: 0, remaining: 0 });

    const submitting = ref(false);
    const submittedOrder = ref(null);
    const submitError = ref(null);

    const items = computed(() => recommendation.value.items || []);

    // Monotonic id for recommendation requests. Each fetch captures its id and
    // only applies its response if no newer fetch has started since, so a slow
    // response for an old slider position can't overwrite a newer one.
    let latestRequestId = 0;
    let debounceTimer = null;

    const fetchRecommendations = async (value) => {
      const requestId = ++latestRequestId;
      fetching.value = true;
      try {
        const data = await api.getRestockingRecommendations(value);
        if (requestId !== latestRequestId) return;
        recommendation.value = data;
        fetchError.value = null;
      } catch (err) {
        if (requestId !== latestRequestId) return;
        // Keep the previous results on screen and show the failure inline.
        fetchError.value =
          "Failed to load restocking recommendations: " + err.message;
        console.error("Failed to load restocking recommendations:", err);
      } finally {
        if (requestId === latestRequestId) fetching.value = false;
      }
    };

    const init = async () => {
      try {
        loading.value = true;
        error.value = null;
        // A zero-budget call is only used to learn full_cost, which sizes the slider.
        const probe = await api.getRestockingRecommendations(0);
        const max = Math.ceil(probe.full_cost / 1000) * 1000;
        maxBudget.value = max;
        budget.value = Math.round(max / 2 / BUDGET_STEP) * BUDGET_STEP;
        await fetchRecommendations(budget.value);
        // With no previous results to fall back on, an initial failure is page-level.
        if (fetchError.value) error.value = fetchError.value;
      } catch (err) {
        error.value =
          "Failed to load restocking recommendations: " + err.message;
      } finally {
        loading.value = false;
      }
    };

    // Debounce slider input: dragging fires many input events, so wait until
    // the value has been stable for DEBOUNCE_MS before refetching. The current
    // table stays visible (no full-page loading state) while the request runs.
    watch(budget, (value, oldValue) => {
      if (loading.value || value === oldValue) return;
      // A new budget makes the last submit result stale.
      submittedOrder.value = null;
      submitError.value = null;
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(
        () => fetchRecommendations(value),
        DEBOUNCE_MS,
      );
    });

    const placeOrder = async () => {
      if (items.value.length === 0 || submitting.value) return;
      submitting.value = true;
      submittedOrder.value = null;
      submitError.value = null;
      try {
        submittedOrder.value = await api.createRestockingOrder({
          budget: budget.value,
          items: items.value.map((i) => ({
            item_sku: i.item_sku,
            quantity: i.quantity,
          })),
        });
      } catch (err) {
        const detail = err.response?.data?.detail;
        submitError.value = detail
          ? `${t("restocking.submitError")}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`
          : t("restocking.submitError");
        console.error("Failed to place restocking order:", err);
      } finally {
        submitting.value = false;
      }
    };

    onMounted(init);
    onBeforeUnmount(() => clearTimeout(debounceTimer));

    return {
      t,
      currentCurrency,
      formatCurrency,
      formatCurrencyWithDecimals,
      BUDGET_STEP,
      loading,
      error,
      fetching,
      fetchError,
      budget,
      maxBudget,
      recommendation,
      items,
      submitting,
      submittedOrder,
      submitError,
      placeOrder,
    };
  },
};
</script>

<style scoped>
.budget-card {
  margin-bottom: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.875rem;
}

.budget-label {
  color: #64748b;
  font-size: 0.875rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
  cursor: pointer;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.375rem;
  font-size: 0.75rem;
  color: #64748b;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  color: #64748b;
  cursor: not-allowed;
}

.notice {
  padding: 0.75rem 1rem;
  border-radius: 8px;
  margin-bottom: 1rem;
  font-size: 0.875rem;
}

.notice-success {
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #065f46;
}

.notice-error {
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #991b1b;
}

.notice-link {
  margin-left: 0.5rem;
  color: #047857;
  font-weight: 600;
}

.empty-state {
  text-align: center;
  padding: 2rem;
  color: #64748b;
  font-size: 0.938rem;
}

.partial-qty {
  margin-left: 0.25rem;
  color: #64748b;
  font-size: 0.813rem;
}

/* Dim (but keep) the previous results while a debounced refetch is in flight */
.table-container.refreshing {
  opacity: 0.6;
  transition: opacity 0.15s ease;
}
</style>

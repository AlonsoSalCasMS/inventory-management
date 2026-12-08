<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="initialLoading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="initError" class="error">{{ initError }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label class="budget-label" for="budget-slider">{{ t('restocking.budgetSliderLabel') }}</label>
          <div class="budget-value">{{ money(budget) }}</div>
        </div>
        <input
          id="budget-slider"
          class="budget-slider"
          type="range"
          min="0"
          :max="maxBudget"
          :step="STEP"
          v-model.number="budget"
          :aria-label="t('restocking.budgetSliderLabel')"
        />
        <div class="budget-scale">
          <span>{{ money(0) }}</span>
          <span>{{ t('restocking.maxBudget') }}: {{ money(fullRestockCost) }}</span>
        </div>
        <div class="budget-exact">
          <label for="budget-input">{{ t('restocking.budgetInputLabel') }}</label>
          <input
            id="budget-input"
            type="number"
            min="0"
            :max="maxBudget"
            step="1"
            :value="budget"
            @change="onBudgetInput($event)"
          />
        </div>
      </div>

      <div v-if="loadError" class="error">{{ loadError }}</div>

      <div class="stats-grid" :class="{ stale: updating }">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.summary.budget') }}</div>
          <div class="stat-value">{{ money(recommendations.budget) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.summary.recommendedTotal') }}</div>
          <div class="stat-value">{{ money(recommendations.total_cost) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.summary.remaining') }}</div>
          <div class="stat-value">{{ money(recommendations.remaining_budget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.summary.itemCount') }}</div>
          <div class="stat-value">{{ items.length }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.summary.leadTime') }}</div>
          <div class="stat-value">{{ items.length ? t('restocking.days', { count: orderLeadTime }) : '-' }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header recs-header">
          <h3 class="card-title">
            {{ t('restocking.recommendations') }} ({{ items.length }})
            <span v-if="updating" class="updating">{{ t('restocking.updating') }}</span>
          </h3>
          <button class="place-order-btn" :disabled="!canPlaceOrder" @click="placeOrder">
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="orderSuccess" class="order-message success-message" role="status">{{ orderSuccess }}</div>
        <div v-if="orderError" class="order-message error-message" role="alert">{{ orderError }}</div>

        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.demandGap') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ translateProductName(item.item_name) }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td class="num">{{ item.demand_gap }}</td>
                <td class="num">
                  <strong>{{ item.recommended_quantity }}</strong>
                  <span v-if="!item.fully_funded" class="partial-tag" :title="t('restocking.partialNote')">
                    {{ t('restocking.partial') }}
                  </span>
                </td>
                <td class="num">{{ money(item.unit_cost, 2) }}</td>
                <td class="num"><strong>{{ money(item.line_total, 2) }}</strong></td>
                <td class="num">{{ item.lead_time_days }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const STEP = 100
const DEBOUNCE_MS = 275

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

    const initialLoading = ref(true)
    const initError = ref(null)
    const loadError = ref(null)
    const fullRestockCost = ref(0)
    const budget = ref(0)
    const updating = ref(false)
    const submitting = ref(false)
    const orderSuccess = ref('')
    const orderError = ref('')
    const recommendations = ref({ budget: 0, total_cost: 0, remaining_budget: 0, items: [] })

    // Slider max: full restock cost rounded up to the next step so the top of the slider funds everything
    const maxBudget = computed(() => Math.max(STEP, Math.ceil(fullRestockCost.value / STEP) * STEP))
    const items = computed(() => recommendations.value.items || [])
    // An order ships when its slowest item arrives
    const orderLeadTime = computed(() => Math.max(0, ...items.value.map(i => i.lead_time_days || 0)))
    const canPlaceOrder = computed(() => items.value.length > 0 && !submitting.value && !updating.value)

    // Server amounts are USD; display converts per locale like the rest of the app
    const money = (amount, decimals = 2) => formatCurrencyWithDecimals(amount || 0, currentCurrency.value, decimals)

    // Stale-response guard: only the most recent request may write results
    let requestId = 0
    let debounceTimer = null

    const fetchRecommendations = async (value) => {
      const myId = ++requestId
      updating.value = true
      loadError.value = null
      try {
        const data = await api.getRestockRecommendations(value)
        if (myId !== requestId) return
        recommendations.value = data
      } catch (err) {
        if (myId !== requestId) return
        loadError.value = t('restocking.loadFailed') + ': ' + (err.response?.data?.detail || err.message)
      } finally {
        if (myId === requestId) updating.value = false
      }
    }

    // Debounce slider movement; mark as updating immediately so Place Order can't use outdated rows
    watch(budget, (value) => {
      if (initialLoading.value) return
      orderSuccess.value = ''
      orderError.value = ''
      updating.value = true
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(() => fetchRecommendations(value), DEBOUNCE_MS)
    })

    const onBudgetInput = (event) => {
      const raw = Number(event.target.value)
      const clamped = Number.isFinite(raw) ? Math.min(Math.max(raw, 0), maxBudget.value) : 0
      budget.value = clamped
      // Reflect clamped value if it differs from what was typed
      event.target.value = clamped
    }

    const init = async () => {
      try {
        // budget=0 returns the full restock cost with no items
        const base = await api.getRestockRecommendations(0)
        fullRestockCost.value = base.full_restock_cost || 0
        // Default to ~50% of max, snapped to the slider step
        const start = Math.round((maxBudget.value * 0.5) / STEP) * STEP
        const data = await api.getRestockRecommendations(start)
        budget.value = start
        recommendations.value = data
      } catch (err) {
        initError.value = t('restocking.loadFailed') + ': ' + (err.response?.data?.detail || err.message)
      } finally {
        initialLoading.value = false
      }
    }

    const formatDate = (value) => {
      const d = new Date(value)
      if (isNaN(d.getTime())) return '-'
      return d.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric', month: 'short', day: 'numeric'
      })
    }

    const placeOrder = async () => {
      if (!canPlaceOrder.value) return
      submitting.value = true
      orderSuccess.value = ''
      orderError.value = ''
      try {
        const order = await api.createRestockOrder({
          // Use the budget the displayed recommendations were computed for
          budget: recommendations.value.budget,
          items: items.value.map(i => ({ item_sku: i.item_sku, quantity: i.recommended_quantity }))
        })
        orderSuccess.value = t('restocking.orderSuccess', {
          orderNumber: order.order_number,
          date: formatDate(order.expected_delivery)
        })
      } catch (err) {
        orderError.value = err.response?.data?.detail || t('restocking.orderFailed') + ': ' + err.message
      } finally {
        submitting.value = false
      }
    }

    onMounted(init)
    onBeforeUnmount(() => {
      clearTimeout(debounceTimer)
      requestId++ // invalidate any in-flight request
    })

    return {
      t, STEP, initialLoading, initError, loadError, fullRestockCost, budget, maxBudget,
      updating, submitting, orderSuccess, orderError, recommendations, items,
      orderLeadTime, canPlaceOrder, money, onBudgetInput, placeOrder, translateProductName
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-value {
  font-size: 1.75rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #3b82f6;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  font-size: 0.813rem;
  color: #64748b;
  margin-top: 0.25rem;
}

.budget-exact {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin-top: 1rem;
  font-size: 0.875rem;
  color: #64748b;
}

.budget-exact input {
  width: 140px;
  padding: 0.375rem 0.625rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 0.875rem;
  color: #0f172a;
}

.stats-grid.stale {
  opacity: 0.6;
  transition: opacity 0.15s;
}

.recs-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.updating {
  margin-left: 0.75rem;
  font-size: 0.813rem;
  font-weight: 500;
  color: #64748b;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.order-message {
  margin: 0 1.5rem 1rem;
  padding: 0.75rem 1rem;
  border-radius: 6px;
  font-size: 0.875rem;
}

.success-message {
  background: #d1fae5;
  color: #065f46;
  border: 1px solid #a7f3d0;
}

.error-message {
  background: #fee2e2;
  color: #991b1b;
  border: 1px solid #fecaca;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

th.num,
td.num {
  text-align: right;
}

.partial-tag {
  margin-left: 0.5rem;
  padding: 0.125rem 0.5rem;
  border-radius: 9999px;
  background: #fef3c7;
  color: #92400e;
  font-size: 0.75rem;
  font-weight: 600;
}
</style>

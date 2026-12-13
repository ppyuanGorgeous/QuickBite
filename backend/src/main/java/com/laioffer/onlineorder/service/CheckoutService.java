package com.laioffer.onlineorder.service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.cache.annotation.CacheEvict;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

/** Persists checkout snapshots before clearing a cart. No payments or fulfillment. */
@Service
public class CheckoutService {
    private final JdbcTemplate jdbc;
    private final AnalyticsEventService events;
    public CheckoutService(JdbcTemplate jdbc, AnalyticsEventService events) {
        this.jdbc = jdbc; this.events = events;
    }

    @Transactional
    @CacheEvict(cacheNames = "cart", key = "#customerId")
    public UUID checkout(long customerId, String sessionId) {
        Long cartId = jdbc.queryForObject("SELECT id FROM carts WHERE customer_id=? FOR UPDATE", Long.class, customerId);
        List<Map<String, Object>> lines = jdbc.queryForList("""
                SELECT i.menu_item_id,m.name AS menu_item_name,m.restaurant_id,i.quantity,i.price
                FROM order_items i JOIN menu_items m ON m.id=i.menu_item_id
                WHERE i.cart_id=? ORDER BY i.id FOR UPDATE OF i
                """, cartId);
        if (lines.isEmpty()) throw new ResponseStatusException(HttpStatus.CONFLICT, "Cannot check out an empty cart");
        long totalCents = 0;
        for (Map<String, Object> line : lines) {
            int quantity = ((Number) line.get("quantity")).intValue();
            if (quantity <= 0) throw new IllegalArgumentException("Cart quantity must be positive");
            totalCents = Math.addExact(totalCents, Math.multiplyExact(cents(line.get("price")), quantity));
        }
        UUID orderId = UUID.randomUUID();
        Timestamp now = Timestamp.from(Instant.now());
        jdbc.update("""
                INSERT INTO checkout_orders(order_id,customer_id,session_id,ordered_at,status,currency,total_cents,updated_at)
                VALUES (?,?,?,?,'COMPLETED','USD',?,?)
                """, orderId, customerId, AnalyticsEventService.sessionKey(sessionId), now, totalCents, now);
        int lineId = 0;
        for (Map<String, Object> line : lines) {
            jdbc.update("""
                    INSERT INTO checkout_order_lines
                        (order_id,line_id,menu_item_id,menu_item_name,restaurant_id,quantity,unit_price_cents,updated_at)
                    VALUES (?,?,?,?,?,?,?,?)
                    """, orderId, ++lineId, line.get("menu_item_id"), line.get("menu_item_name"),
                    line.get("restaurant_id"), line.get("quantity"), cents(line.get("price")), now);
        }
        events.record(customerId, sessionId, "checkout_completed", orderId);
        jdbc.update("DELETE FROM order_items WHERE cart_id=?", cartId);
        jdbc.update("UPDATE carts SET total_price=0 WHERE id=?", cartId);
        return orderId;
    }

    static long cents(Object value) {
        BigDecimal price = value instanceof BigDecimal ? (BigDecimal) value : new BigDecimal(value.toString());
        if (price.signum() < 0) throw new IllegalArgumentException("Price must be nonnegative");
        return price.setScale(2, RoundingMode.UNNECESSARY).movePointRight(2).longValueExact();
    }
}

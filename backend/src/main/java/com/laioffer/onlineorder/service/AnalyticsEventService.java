package com.laioffer.onlineorder.service;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.Set;
import java.util.UUID;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/** Authenticated API events, not inferred browser page impressions. */
@Service
public class AnalyticsEventService {
    private static final Logger LOGGER = LoggerFactory.getLogger(AnalyticsEventService.class);
    private static final Set<String> TYPES = Set.of("view_menu", "add_to_cart", "checkout_started", "checkout_completed");
    private final JdbcTemplate jdbc;

    public AnalyticsEventService(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    public void record(long customerId, String sessionId, String type, UUID orderId) {
        if (!TYPES.contains(type) || sessionId == null || sessionId.isBlank() || sessionId.length() > 128)
            throw new IllegalArgumentException("Invalid analytics event");
        if (type.equals("checkout_completed") && orderId == null)
            throw new IllegalArgumentException("Completed checkout requires an archived order");
        Timestamp now = Timestamp.from(Instant.now());
        jdbc.update("""
                INSERT INTO analytics_events
                    (event_id,customer_id,session_id,event_type,event_at,order_id,updated_at)
                VALUES (?,?,?,?,?,?,?)
                """, UUID.randomUUID(), customerId, sessionKey(sessionId), type, now, orderId, now);
    }

    /** Noncritical observation events must not make a successful business operation look failed. */
    public void recordBestEffort(long customerId, String sessionId, String type) {
        try { record(customerId, sessionId, type, null); }
        catch (DataAccessException exception) { LOGGER.warn("Could not persist API analytics event type={}", type); }
    }

    /** Do not store a live authentication cookie/session identifier in analytical tables. */
    public static String sessionKey(String sessionId) {
        if (sessionId == null || sessionId.isBlank() || sessionId.length() > 128)
            throw new IllegalArgumentException("Invalid analytics session");
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(sessionId.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 is unavailable", exception);
        }
    }
}

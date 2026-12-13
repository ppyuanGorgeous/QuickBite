-- Strict ordered, authenticated customer/session/UTC-day cohort. Repeated events count once.
-- API-observed events, not page impressions; steps must occur in nondecreasing time order.
WITH views AS (
 SELECT customer_key,session_id,date_key,min(event_at) AS view_at FROM fact_event
 WHERE event_type='view_menu' AND date_key BETWEEN :start_date AND :end_date
 GROUP BY customer_key,session_id,date_key
), adds AS (
 SELECT v.*,min(e.event_at) AS add_at FROM views v LEFT JOIN fact_event e
 ON e.customer_key=v.customer_key AND e.session_id=v.session_id AND e.date_key=v.date_key
 AND e.event_type='add_to_cart' AND e.event_at>=v.view_at
 GROUP BY v.customer_key,v.session_id,v.date_key
), starts AS (
 SELECT a.*,min(e.event_at) AS start_at FROM adds a LEFT JOIN fact_event e
 ON e.customer_key=a.customer_key AND e.session_id=a.session_id AND e.date_key=a.date_key
 AND e.event_type='checkout_started' AND e.event_at>=a.add_at
 GROUP BY a.customer_key,a.session_id,a.date_key
), completed AS (
 SELECT s.*,min(e.event_at) AS completed_at FROM starts s LEFT JOIN fact_event e
 ON e.customer_key=s.customer_key AND e.session_id=s.session_id AND e.date_key=s.date_key
 AND e.event_type='checkout_completed' AND e.event_at>=s.start_at
 GROUP BY s.customer_key,s.session_id,s.date_key
)
SELECT count(*) AS viewed_sessions, count(add_at) AS added_sessions,
 count(start_at) AS checkout_started_sessions, count(completed_at) AS completed_sessions,
 CASE WHEN count(*)=0 THEN NULL ELSE round(1.0*count(completed_at)/count(*),6) END AS view_to_checkout_rate
FROM completed;

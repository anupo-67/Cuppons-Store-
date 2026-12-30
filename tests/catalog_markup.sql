-- Run on a disposable V68 database.
begin;
set local plpgsql.check_asserts = on;
do $$
declare uid bigint:=719907; other bigint:=719908; k text; r jsonb;
begin
  assert not has_function_privilege('anon','set_user_catalog_markup(bigint,numeric,numeric)','EXECUTE');
  assert not has_function_privilege('authenticated','set_user_catalog_markup(bigint,numeric,numeric)','EXECUTE');
  insert into users(tg_id,balance) values(uid,100),(other,100);
  perform set_user_price(uid,'saved',12,null);
  perform set_user_catalog_markup(uid,150,null);
  assert (select catalog_markup from users where tg_id=other) is null;
  begin
    perform set_user_catalog_markup(uid,90,null);
    raise exception 'stale admin change accepted';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  begin
    perform web_reserve_priced(uid,'CH-stale','stale','saved','Old',1,12,12,10,5);
    raise exception 'stale personal price accepted';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  begin
    perform web_reserve_priced(uid,'WB-low','low','new','New',1,25,25,10,151);
    raise exception 'increased margin ignored';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  assert (select balance from users where tg_id=uid)=100;
  r:=web_reserve_priced(uid,'AP-all','new','new','New',1,25,25,10,10);
  assert (r->'order'->>'personal_price')::boolean;
  r:=store_finish_order('AP-all','completed',null,'["unit1"]',10,25,'supplier');
  assert (r->'order'->>'charged')::numeric=25;
  k:=stock_manage('create',null,'{"name":"Stock","category":"Test","price":7,"cost":2,"max_qty":5,"low_at":1}','test')->>'key';
  perform stock_manage('import',k,'{"items":["u1","u2","u3"]}','test');
  perform stock_manage('publish',k,'{}','test');
  r:=stock_buy_priced(uid,k,2,7,'WB-all','private',false,k,5,5);
  assert (r->'order'->>'charged')::numeric=10;
  perform set_user_catalog_markup(uid,0,150);
  r:=web_reserve_priced(uid,'WB-zero','zero','new','New',1,10,10,10,0);
  assert (r->'order'->>'personal_price')::boolean;
  perform set_user_catalog_markup(uid,null,0);
  assert (select product_prices->>'saved' from users where tg_id=uid)='12';
  r:=web_reserve_priced(uid,'CH-reset','reset','saved','Old',1,12,12,10,5);
  assert (r->'order'->>'held')::numeric=12;
  assert (select balance from users where tg_id=uid)=43;
  assert (select count(*) from audit_log where action='user_catalog_markup' and target=uid::text)=3;
end $$;
rollback;

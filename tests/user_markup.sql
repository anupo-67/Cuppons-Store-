-- Disposable V67 database. The user's fixed price and markup share one rule slot.
begin;
set local plpgsql.check_asserts = on;
do $$
declare
  uid bigint:=719903; k text; r jsonb; item text:='Plan:1M';
begin
  assert not has_function_privilege('anon','set_user_price_rule(bigint,text,text,text)','EXECUTE');
  assert not has_function_privilege('authenticated','user_price_unit(text,numeric)','EXECUTE');
  assert user_price_unit('markup:150',10)=25;
  assert user_price_unit('markup:97',10)=19.7;
  assert user_price_unit('markup:0.000001',0.000001)=0.000002;
  insert into users(tg_id,balance) values(uid,100);
  perform set_user_price(uid,item,16,null);
  perform set_user_price_rule(uid,item,'markup:150','16');
  begin
    perform set_user_price_rule(uid,item,'markup:97','16');
    raise exception 'stale rule edit accepted';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  begin
    perform web_reserve_priced(uid,'CH-rate-stale','rate-stale',item,'Private',1,25,25,11,10);
    raise exception 'stale cost accepted';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  begin
    perform web_reserve_priced(uid,'AP-rate-floor','rate-floor',item,'Private',1,25,25,10,151);
    raise exception 'margin bypassed';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  assert (select balance from users where tg_id=uid)=100;
  r:=web_reserve_priced(uid,'AP-rate','rate',item,'Private',2,50,25,10,5);
  assert (r->'order'->>'personal_price')::boolean;
  r:=store_finish_order('AP-rate','completed',null,'["unit1","unit2"]',20,50,'supplier');
  assert (r->'order'->>'charged')::numeric=50;
  k:=stock_manage('create',null,'{"name":"Private","category":"Test","price":4,"cost":2,"max_qty":5,"low_at":1}','test')->>'key';
  perform stock_manage('import',k,'{"items":["unit1","unit2","unit3"]}','test');
  perform stock_manage('publish',k,'{}','test');
  begin
    perform stock_buy_priced(uid,k,1,4,'WB-rate-stale','private-stale',false,item,25,10);
    raise exception 'stale own-stock quote accepted';
  exception when raise_exception then assert sqlerrm='price_changed'; end;
  r:=stock_buy_priced(uid,k,2,4,'WB-rate','private-rate',false,item,5,10);
  assert (r->'order'->>'charged')::numeric=10;
  assert (select balance from users where tg_id=uid)=40;
  perform set_user_price_rule(uid,item,'12.34','markup:150');
  assert (select product_prices->>item from users where tg_id=uid)='12.34';
  perform set_user_price_rule(uid,item,'markup:0','12.34');
  perform set_user_price_rule(uid,item,null,'markup:0');
  assert (select product_prices from users where tg_id=uid)='{}';
end $$;
rollback;

"""Map observations from the running game to policy inputs, without using future draws."""


def switch_locked(records):
    """Only confirmed restrictions apply. Pending mail can contain different rules."""
    active=records.get('/root/Main/Landlord',{}).get('fine_print') or []
    return any(isinstance(fp,dict) and fp.get('num')==31 for fp in active)


def post_rent(paid, left, turn, previous=None):
    """Use actual changes in paid rent even when an item shifts the rent date.

    previous is the last observed view in this game. For a cold start use the
    length of the new rent period. No calendar of absolute spin numbers.
    """
    if not paid or left<=0:
        return False
    if previous and previous.get('turn') in (turn,turn-1):
        old=previous['observation']
        if 'paid' in old:
            if old['paid']!=paid:
                return paid==old['paid']+1
            if previous['turn']==turn:
                return bool(old.get('post'))
            return False
    lengths=(0,5,6,6,7,7,8,8,9,9)
    return left==(lengths[paid] if 0<paid<len(lengths) else 10)


def shop_context(view, actions):
    """Keep the post-rent bonus for rerolls, but not a later bonus pack."""
    t=view['turn']
    o=view['observation']
    for row in reversed(actions):
        if row['turn']==t and o['phase']=='symbol':
            a=row['action']
            if a['type']=='open':
                return False
            if 'input' in row and row['input']['observation']['phase']=='symbol':
                return a['type']=='reroll' and bool(row['input']['observation'].get('post'))
        if 'input' in row:
            return post_rent(o['paid'],o['spins_left'],t,row['input'])
    return post_rent(o['paid'],o['spins_left'],t)

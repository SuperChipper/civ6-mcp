"""Bounded player-view scan for the settlement board. Never use replay dumps."""

from civ_mcp.lua._helpers import _LUA_RES_VISIBLE, SENTINEL, lua_int


def build_site_scan(x: int, y: int, radius: int) -> str:
    # Include a halo for the city-spacing check, even across the map seam.
    return f"""
local ax, ay, r = {lua_int(x)}, {lua_int(y)}, {lua_int(radius) + 3}
local me = Game.GetLocalPlayer()
local vis = PlayersVisibility[me]
local pTech = Players[me]:GetTechs()
local w,h = Map.GetGridSize()
{_LUA_RES_VISIBLE}
if ax<0 or ay<0 or ax>=w or ay>=h or not vis:IsRevealed(ay*w+ax) then
    print('SITE_ERROR|Choose a revealed origin on the map')
    print('{SENTINEL}')
    return
end
print('SITE_TURN|'..Game.GetCurrentGameTurn()..'|'..w)
local count=0
for y=math.max(0,ay-r),math.min(h-1,ay+r) do
    for x=0,w-1 do
        local i=y*w+x
        if vis:IsRevealed(i) and Map.GetPlotDistance(ax,ay,x,y)<=r then
            local p=Map.GetPlot(x,y)
            local terrain=GameInfo.Terrains[p:GetTerrainType()].TerrainType
            local featureId=p:GetFeatureType()
            local f=featureId>=0 and GameInfo.Features[featureId] or nil
            local feat=f and f.FeatureType or '-'
            local wonder=f and (f.NaturalWonder==true or f.NaturalWonder==1)
            local blocked=p:IsWater() or p:IsMountain() or p:IsImpassable() or wonder
                or (f and (f.Settlement==false or f.Settlement==0))
            local res='-'
            local resourceId=p:GetResourceType()
            local a=resourceId>=0 and GameInfo.Resources[resourceId] or nil
            if a and resVisible(a) then
                local tag=a.ResourceClassType=='RESOURCECLASS_LUXURY' and '+'
                    or a.ResourceClassType=='RESOURCECLASS_STRATEGIC' and '*' or ''
                res=a.ResourceType:gsub('^RESOURCE_','')..tag
            end
            local state,food,prod='fog','-','-'
            if vis:IsVisible(i) then
                local who=p:GetOwner()
                if p:IsCity() then state=who==me and 'own_city' or 'city'
                elseif p:GetDistrictType()>=0 or who>=0 then state='taken'
                else state='free' end
                food,prod=p:GetYield(0),p:GetYield(1)
            end
            local wet=p:IsFreshWater() and 'fresh' or p:IsCoastalLand() and 'coast' or 'dry'
            local kind=wonder and 'wonder' or blocked and 'blocked' or 'land'
            print(table.concat({{'SITE',x,y,terrain,feat,kind,wet,p:IsRiver() and 1 or 0,
                res,state,food,prod}},'|'))
            count=count+1
        end
    end
end
print('SITE_COUNT|'..count)
print('{SENTINEL}')
"""

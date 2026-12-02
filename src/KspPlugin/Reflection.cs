using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using KSPAssistantBridge.Core;

namespace KSPAssistantBridge.Plugin
{
    // Called exclusively by the Unity thread. Member/type lookups are cached, including misses.
    internal static class R
    {
        static readonly Dictionary<string, Type> types = new Dictionary<string, Type>();
        static readonly Dictionary<Type, Dictionary<string, MemberInfo>> members = new Dictionary<Type, Dictionary<string, MemberInfo>>();
        const BindingFlags Flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static;
        public static Type Type(string name)
        {
            Type result; if (types.TryGetValue(name, out result)) return result;
            foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies()) { result = assembly.GetType(name, false); if (result != null) break; }
            types[name] = result; return result;
        }
        public static object Get(object target, params string[] names)
        {
            if (target == null || (target is UnityEngine.Object && (UnityEngine.Object)target == null)) return null;
            Type type = target as Type ?? target.GetType(); object instance = target is Type ? null : target;
            foreach (string name in names)
            {
                Dictionary<string, MemberInfo> map;
                if (!members.TryGetValue(type, out map)) { map = new Dictionary<string, MemberInfo>(); members[type] = map; }
                MemberInfo member;
                if (!map.TryGetValue(name, out member))
                {
                    member = (MemberInfo)type.GetField(name, Flags) ?? type.GetProperty(name, Flags); map[name] = member;
                }
                try
                {
                    if (member is FieldInfo) return ((FieldInfo)member).GetValue(instance);
                    var property = member as PropertyInfo;
                    if (property != null && property.GetIndexParameters().Length == 0) return property.GetValue(instance, null);
                }
                catch (TargetInvocationException) { } catch (ArgumentException) { } catch (NullReferenceException) { }
            }
            return null;
        }
        public static object Instance(string name) { var value = Get(Type(name), "Instance", "instance"); return value is UnityEngine.Object && (UnityEngine.Object)value == null ? null : value; }
        public static IEnumerable<object> Items(object value)
        {
            var enumerable = value as IEnumerable; if (enumerable == null || value is string) yield break;
            foreach (object item in enumerable) if (item != null) yield return item;
        }
        public static object Scalar(object value)
        {
            if (value == null) return null;
            if (value is string || value is bool) return value;
            if (value.GetType().IsEnum) return value.ToString();
            if (value is float || value is double || value is decimal) return Data.Number(Convert.ToDouble(value, CultureInfo.InvariantCulture));
            if (value is byte || value is short || value is int || value is long || value is ushort || value is uint || value is ulong) return value;
            return null;
        }
        public static Dictionary<string, object> Fields(object value, params string[] names)
        {
            var result = new Dictionary<string, object>(); foreach (string name in names) { var v = Scalar(Get(value, name)); if (v != null) result[name] = v; } return result;
        }
        public static Dictionary<string, object> Vector(object value)
        {
            return Data.Map("x", Scalar(Get(value, "x")), "y", Scalar(Get(value, "y")), "z", Scalar(Get(value, "z")));
        }
        public static object ReadStringMethod(object target, string name, string argument)
        {
            if (target == null || (target is UnityEngine.Object && (UnityEngine.Object)target == null)) return null;
            var method = target.GetType().GetMethod(name, Flags, null, new[] { typeof(string) }, null);
            if (method == null) return null;
            try { return Scalar(method.Invoke(target, new object[] { argument })); } catch (TargetInvocationException) { return null; }
        }
    }
}
